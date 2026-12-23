import 'package:flet/flet.dart';
import 'package:flutter/services.dart';

/// Passes calls from Python to MediaControlsPlugin.kt, and what the user pressed back.
class MediaControlsService extends FletService {
  MediaControlsService({required super.control});

  static const _channel = MethodChannel("gluontools/media_controls");

  @override
  void init() {
    super.init();
    control.addInvokeMethodListener(_invokeMethod);
    _channel.setMethodCallHandler((call) async {
      if (call.method == "action") {
        final arguments = Map<String, dynamic>.from(call.arguments as Map);
        control.triggerEvent("action", arguments);
      }
    });
  }

  Future<dynamic> _invokeMethod(String name, dynamic args) async {
    switch (name) {
      case "show":
        await _channel.invokeMethod("show", {
          "title": args["title"]?.toString() ?? "",
          "artist": args["artist"]?.toString() ?? "",
          "duration": (args["duration"] as num?)?.toInt() ?? 0,
          "position": (args["position"] as num?)?.toInt() ?? 0,
          "playing": args["playing"] == true,
        });
        break;
      case "hide":
        await _channel.invokeMethod("hide");
        break;
      default:
        throw Exception("Unknown MediaControls method: $name");
    }
  }

  @override
  void dispose() {
    control.removeInvokeMethodListener(_invokeMethod);
    _channel.setMethodCallHandler(null);
    _channel.invokeMethod("hide").catchError((_) => null);
    super.dispose();
  }
}
