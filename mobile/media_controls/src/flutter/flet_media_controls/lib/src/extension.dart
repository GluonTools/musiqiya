import 'package:flet/flet.dart';

import 'media_controls.dart';

class Extension extends FletExtension {
  @override
  FletService? createService(Control control) {
    switch (control.type) {
      case "MediaControls":
        return MediaControlsService(control: control);
      default:
        return null;
    }
  }
}
