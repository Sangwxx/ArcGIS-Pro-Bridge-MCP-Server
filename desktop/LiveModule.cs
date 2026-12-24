using System;
using System.IO;
using System.IO.Pipes;
using System.Linq;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using ArcGIS.Desktop.Core;
using ArcGIS.Desktop.Framework.Contracts;
using ArcGIS.Desktop.Framework.Threading.Tasks;
using ArcGIS.Desktop.Mapping;

namespace ProBridge;

[System.Runtime.Versioning.SupportedOSPlatform("windows8.1")]
internal class LiveModule : Module
{
    private readonly CancellationTokenSource shutdown = new();

    protected override bool Initialize()
    {
        _ = Task.Run(() => ServeAsync(shutdown.Token));
        return true;
    }

    protected override void Uninitialize() => shutdown.Cancel();

    internal static object Capture()
    {
        var project = Project.Current;
        var view = MapView.Active;
        var map = view?.Map;
        if (project == null)
            return new { status = "no_project" };

        var info = new { name = project.Name, path = project.Path, unsaved = project.IsDirty };
        if (map == null)
            return new { status = "no_active_map", project = info };

        var extent = view!.Extent;
        var layers = map.GetLayersAsFlattenedList();
        var selected = map.GetSelection().ToDictionary();
        return new
        {
            status = "success",
            project = info,
            map = new
            {
                name = map.Name,
                map_id = MapCommands.MapId(project, map),
                wkid = map.SpatialReference?.Wkid,
                crs = map.SpatialReference?.Name,
                extent = extent == null ? null : new[] { extent.XMin, extent.YMin, extent.XMax, extent.YMax },
                selection_count = map.SelectionCount,
                layer_count = layers.Count,
                layers = layers.Select(layer => new
                {
                    name = layer.Name,
                    layer_id = layer.URI,
                    type = layer.GetType().Name,
                    visible = layer.IsVisible
                }).ToArray(),
                selection = selected.Select(pair => new
                {
                    name = pair.Key.Name,
                    layer_id = pair.Key.URI,
                    count = pair.Value.Count,
                    object_ids = pair.Value.Take(100).ToArray()
                }).ToArray()
            }
        };
    }

    private static async Task ServeAsync(CancellationToken stop)
    {
        // 按进程隔离，单次连接仅允许一个有长度上限的请求。
        var name = $"Sangwxx.ProBridge.v4.{Environment.ProcessId}";
        while (!stop.IsCancellationRequested)
        {
            try
            {
                using var pipe = new NamedPipeServerStream(name, PipeDirection.InOut, 1,
                    PipeTransmissionMode.Byte, PipeOptions.Asynchronous | PipeOptions.CurrentUserOnly);
                await pipe.WaitForConnectionAsync(stop);
                using var deadline = CancellationTokenSource.CreateLinkedTokenSource(stop);
                deadline.CancelAfter(TimeSpan.FromSeconds(30));
                object data;
                try
                {
                    var bytesIn = new byte[8192];
                    int length = 0;
                    while (length < bytesIn.Length)
                    {
                        int size = await pipe.ReadAsync(bytesIn.AsMemory(length), deadline.Token);
                        if (size == 0) throw new EndOfStreamException();
                        length += size;
                        if (bytesIn[length - 1] == 10) break;
                    }
                    if (bytesIn[length - 1] != 10) throw new InvalidDataException("请求过大。");
                    var request = JsonSerializer.Deserialize<JsonElement>(bytesIn.AsSpan(0, length));
                    if (request.GetProperty("action").GetString() == "layout")
                        deadline.CancelAfter(TimeSpan.FromSeconds(180));
                    var token = deadline.Token;
                    data = await QueuedTask.Run(() => MapCommands.Execute(request, token)).WaitAsync(token);
                }
                catch (Exception ex) when (!stop.IsCancellationRequested)
                {
                    data = new { status = "error", message = ex.Message };
                }
                var bytes = JsonSerializer.SerializeToUtf8Bytes(data);
                await pipe.WriteAsync(bytes, deadline.Token);
                await pipe.WriteAsync(new byte[] { 10 }, deadline.Token);
                // 等待客户端关闭或超时，避免同步等待阻塞下一次请求。
                await pipe.ReadAsync(new byte[1], deadline.Token);
            }
            catch (OperationCanceledException) when (stop.IsCancellationRequested) { return; }
            catch (Exception ex)
            {
                System.Diagnostics.Trace.TraceWarning(ex.Message);
                await Task.Delay(500, stop);
            }
        }
    }
}
