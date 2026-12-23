"""Preferences: folders and format, and how much space the music takes."""
from __future__ import annotations

from pathlib import Path

from gi.repository import Adw, Gtk

from .. import __version__, carbon, savings, updates
from ..library import StorageReport, format_size, storage_report
from ..settings import AUDIO_FORMATS
from .common import choose_folder, in_background, short_path

STORAGE_VIEWS = {"total": "Total", "folders": "By folder", "files": "By file"}
MAX_ROWS = 200  # rows listed per storage view


class PreferencesDialog(Adw.PreferencesDialog):
    def __init__(self, window, page: str = "general"):
        super().__init__(title="Preferences", search_enabled=False)
        self.window = window
        self.report: StorageReport | None = None
        self.add(self._general_page())
        self.add(self._storage_page())
        self.add(self._impact_page())
        self.set_visible_page_name(page)
        self.load_storage()

    # ----- general -----

    def _general_page(self) -> Adw.PreferencesPage:
        settings = self.window.settings
        page = Adw.PreferencesPage(title="General", icon_name="preferences-system-symbolic", name="general")

        folders = Adw.PreferencesGroup(title="Folders")
        self.music_row = self._folder_row("Music folder", Path(settings.music_folder),
                                          "Scanned for music; downloads go here at first", self.set_music_folder)
        self.download_row = self._folder_row("Download to", settings.download_folder,
                                             "The last folder used; the download dialog can change it",
                                             self.set_download_folder)
        folders.add(self.music_row)
        folders.add(self.download_row)
        page.add(folders)

        audio = Adw.PreferencesGroup(title="Downloads")
        self.format_keys = list(AUDIO_FORMATS)
        self.format_row = Adw.ComboRow(title="Audio format", model=Gtk.StringList.new(list(AUDIO_FORMATS.values())))
        self.format_row.set_selected(self.format_keys.index(settings.audio_format))
        self.format_row.connect("notify::selected", self._on_format)
        audio.add(self.format_row)
        self.play_keys = ["musiqiya", "app"]
        self.play_row = Adw.ComboRow(title="Play tracks in",
                                     model=Gtk.StringList.new(["Musiqiya (measures listening time)",
                                                               "Your music app (estimated)"]))
        self.play_row.set_selected(self.play_keys.index(settings.play_in) if settings.play_in in self.play_keys else 0)
        self.play_row.connect("notify::selected", self._on_play_in)
        backend = self.window.backend
        tools = Adw.ActionRow(title="Tools", use_markup=False, css_classes=["property"],
                              subtitle=f"ffmpeg: {short_path(backend.ffmpeg) if backend.ffmpeg else 'not found'}\n"
                                       f"deno: {short_path(backend.deno) if backend.deno else 'not found'}")
        tools.set_subtitle_selectable(True)
        audio.add(tools)
        page.add(audio)
        listening = Adw.PreferencesGroup(title="Listening")
        listening.add(self.play_row)
        self.device_row = Adw.EntryRow(title="This device's name", text=settings.device,
                                       show_apply_button=True, use_markup=False,
                                       tooltip_text="Plays are shared with your other devices through the music "
                                                    "folder, in .musiqiya/<this name>.jsonl")
        self.device_row.connect("apply", self._on_device_name)
        listening.add(self.device_row)
        self.suggest_row = Adw.SwitchRow(title="Point out forgotten songs", active=settings.suggest_forgotten,
                                         subtitle="Once a week: one you have not played in six months, or never")
        self.suggest_row.connect("notify::active",
                                 lambda row, _: self.window.set_suggest_forgotten(row.get_active()))
        listening.add(self.suggest_row)
        self.mix_row = Adw.SwitchRow(title="Mix them into what is playing", active=settings.mix_forgotten,
                                     subtitle="One after every four songs, with the same tags, artist or playlists")
        self.mix_row.connect("notify::active", self._on_mix)
        listening.add(self.mix_row)
        page.add(listening)

        newer = Adw.PreferencesGroup(title="Updates",
                                     description="New versions arrive with your system's updates."
                                     if updates.from_apt() else
                                     "Once a day, Musiqiya asks GitHub whether there is a newer version. "
                                     "It sends nothing about you or your music, and installs nothing.")
        self.updates_row = Adw.SwitchRow(title="Check for updates", active=settings.check_updates,
                                         visible=not updates.from_apt())
        self.updates_row.connect("notify::active", lambda row, _: self.window.set_check_updates(row.get_active()))
        newer.add(self.updates_row)
        self.version_row = Adw.ActionRow(title=f"Version {__version__}", use_markup=False)
        self.check_now = Gtk.Button(label="Check Now", valign=Gtk.Align.CENTER)
        self.check_now.connect("clicked", self._on_check_now)
        self.version_row.add_suffix(self.check_now)
        newer.add(self.version_row)
        page.add(newer)
        return page

    def _on_check_now(self, button) -> None:
        button.set_sensitive(False)
        self.version_row.set_subtitle("Asking GitHub…")

        def done(text: str) -> None:
            button.set_sensitive(True)
            self.version_row.set_subtitle(text)
        self.window.check_updates(on_done=done)

    def _on_device_name(self, row) -> None:
        from ..devicelog import safe_name
        settings = self.window.settings
        name = safe_name(row.get_text())
        settings.device_name = name
        settings.save()
        row.set_text(name)
        log = self.window.library.log
        if log is not None:
            log.rename(name)
        self.window.refresh_wanted()
        self.window.library.import_logs()
        self.show_impact()

    def _on_mix(self, row, _param) -> None:
        self.window.settings.mix_forgotten = row.get_active()
        self.window.settings.save()

    def _on_play_in(self, row, _param) -> None:
        self.window.settings.play_in = self.play_keys[row.get_selected()]
        self.window.settings.save()

    def _folder_row(self, title: str, folder: Path, tooltip: str, on_chosen) -> Adw.ActionRow:
        row = Adw.ActionRow(title=title, subtitle=short_path(folder), use_markup=False, tooltip_text=tooltip)
        button = Gtk.Button(label="Change…", valign=Gtk.Align.CENTER)
        button.connect("clicked", lambda *_: choose_folder(self.window, on_chosen, initial=folder, title=title))
        row.add_suffix(button)
        return row

    def set_music_folder(self, folder: Path) -> None:
        settings = self.window.settings
        settings.music_folder = str(folder)
        if not settings.last_download_folder:
            self.download_row.set_subtitle(short_path(folder))
        settings.save()
        self.music_row.set_subtitle(short_path(folder))
        self.window.library.attach_log(settings.device_log())
        self.window.rescan()
        self.load_storage()

    def set_download_folder(self, folder: Path) -> None:
        self.window.settings.remember_download_folder(folder)
        self.window.settings.save()
        self.download_row.set_subtitle(short_path(folder))

    def _on_format(self, row, _param) -> None:
        self.window.settings.audio_format = self.format_keys[row.get_selected()]
        self.window.settings.save()

    # ----- storage -----

    def _storage_page(self) -> Adw.PreferencesPage:
        page = Adw.PreferencesPage(title="Storage", icon_name="drive-harddisk-symbolic", name="storage")
        summary = Adw.PreferencesGroup(title="Music on This Device",
                                       description="Most listened first. Plays are counted when you open "
                                                   "a track from Musiqiya.")
        self.total_row = Adw.ActionRow(title="Total", subtitle="Measuring…", use_markup=False)
        self.view_keys = list(STORAGE_VIEWS)
        self.view_row = Adw.ComboRow(title="Show", model=Gtk.StringList.new(list(STORAGE_VIEWS.values())))
        self.view_row.connect("notify::selected", lambda *_: self.show_storage())
        summary.add(self.total_row)
        summary.add(self.view_row)
        self.limit_row = Adw.SpinRow.new_with_range(0, 10000, 1)
        self.limit_row.set_title("Space limit (GB)")
        self.limit_row.set_subtitle("When it is passed, Musiqiya proposes songs to delete; you decide. 0: no limit")
        self.limit_row.set_value(self.window.settings.space_limit_gb)
        self.limit_row.connect("notify::value", lambda row, _: self.window.set_space_limit(row.get_value()))
        summary.add(self.limit_row)
        page.add(summary)
        self.details = Adw.PreferencesGroup()
        page.add(self.details)
        self.storage_page = page
        return page

    # ----- listening and savings -----

    def _impact_page(self) -> Adw.PreferencesPage:
        page = Adw.PreferencesPage(title="Savings", icon_name="power-profile-power-saver-symbolic", name="impact")
        listening = Adw.PreferencesGroup(title="Listening",
                                         description="Measured in Musiqiya's player: only what you really hear. "
                                                     "A track opened in another app counts as one full listen.")
        self.impact_rows = {}
        for key, title in (("plays", "Plays"), ("time", "Listening time"), ("month", "Plays in the last 30 days"),
                           ("downloaded", "Downloaded")):
            row = Adw.ActionRow(title=title, use_markup=False)
            label = Gtk.Label(css_classes=["dim-label", "numeric"])
            row.add_suffix(label)
            listening.add(row)
            self.impact_rows[key] = label
            if key == "time":
                self.time_row = row
        page.add(listening)
        self.devices_group = Adw.PreferencesGroup(
            title="By device", description="Other devices' plays arrive with the music folder when it is synced "
                                           "(Syncthing, Sync Master…), from .musiqiya/ inside it.")
        self.device_rows: list[Adw.ActionRow] = []
        page.add(self.devices_group)

        for key, (title, description) in savings.COMPARISONS.items():
            group = Adw.PreferencesGroup(title=title, description=description)
            for what, label_text in (("data", "Data not streamed"), ("energy", "Electricity, approximately"),
                                     ("co2", "CO₂, approximately")):
                row = Adw.ActionRow(title=label_text, use_markup=False)
                label = Gtk.Label(css_classes=["numeric"])
                row.add_suffix(label)
                group.add(row)
                self.impact_rows[f"{key}.{what}"] = label
            page.add(group)

        how = Adw.PreferencesGroup(title="How It Is Estimated",
                                   description="Data saved: listening time × the stream's bitrate, minus what the "
                                               "downloads used. Electricity: data × energy per GB for networks and "
                                               "data centres. CO₂: electricity × the carbon intensity of the grid "
                                               "where you are. Treat electricity and CO₂ as orders of magnitude.")
        table = carbon.load_table()
        self.country_codes = [""] + list(carbon.country_names(table))
        detected, detected_how = carbon.detect_country()
        auto = carbon.grid_intensity("", table)
        names = [f"Automatic: {auto.name}"] + list(carbon.country_names(table).values())
        self.country_row = Adw.ComboRow(title="Country", model=Gtk.StringList.new(names),
                                        subtitle=f"Found {detected_how}" if detected else "Not found: world average",
                                        enable_search=True)
        settings = self.window.settings
        self.country_row.set_selected(self.country_codes.index(settings.country)
                                      if settings.country in self.country_codes else 0)
        self.country_row.connect("notify::selected", self._on_country)
        how.add(self.country_row)
        self.grid_row = Adw.ActionRow(title="Carbon intensity of electricity", use_markup=False)
        how.add(self.grid_row)
        low, high = savings.KWH_PER_GB_RANGE
        self.energy_row = Adw.SpinRow.new_with_range(0.001, 0.2, 0.001)
        self.energy_row.set_digits(3)
        self.energy_row.set_title("Energy per GB moved (kWh)")
        self.energy_row.set_subtitle(f"Published estimates: about {low}–{high}")
        self.energy_row.set_value(settings.kwh_per_gb)
        self.energy_row.connect("notify::value", self._on_energy)
        how.add(self.energy_row)
        page.add(how)
        self.show_impact()
        return page

    def _on_country(self, row, _param) -> None:
        self.window.settings.country = self.country_codes[row.get_selected()]
        self.window.settings.save()
        self.window.update_grid()
        self.show_impact()

    def _on_energy(self, row, _param) -> None:
        self.window.settings.kwh_per_gb = round(row.get_value(), 4)
        self.window.settings.save()
        self.window.update_badge()
        self.show_impact()

    def show_impact(self) -> None:
        library, grid = self.window.library, self.window.grid
        history = library.play_history()
        use = savings.usage(history)
        rows = self.impact_rows
        rows["plays"].set_label(str(use.plays))
        rows["time"].set_label(savings.format_hours(use.seconds))
        totals = library.listen_totals()
        self.time_row.set_subtitle(f"{savings.format_hours(totals['measured'])} measured in Musiqiya's player · "
                                   f"{savings.format_hours(totals['estimated'])} estimated (opened in other apps)")
        rows["plays"].set_label(str(totals["plays"]))
        rows["month"].set_label(str(use.plays_last_30_days))
        for row in self.device_rows:
            self.devices_group.remove(row)
        self.device_rows = []
        by_device = library.device_totals()
        self.devices_group.set_visible(any(device for device, _, _ in by_device))
        for device, seconds, plays in by_device:
            name = f"{self.window.settings.device} (this device)" if device is None else device
            row = Adw.ActionRow(title=name, use_markup=False)
            row.add_suffix(Gtk.Label(label=f"{plays} plays · {savings.format_hours(seconds)}",
                                     css_classes=["dim-label", "numeric"]))
            self.devices_group.add(row)
            self.device_rows.append(row)
        rows["downloaded"].set_label(savings.format_bytes(library.downloaded_bytes()))
        for key, result in self.window.compute_savings().items():
            rows[f"{key}.data"].set_label(savings.format_bytes(result.saved_bytes))
            rows[f"{key}.energy"].set_label("≈ " + savings.format_energy(result.kwh))
            rows[f"{key}.co2"].set_label("≈ " + savings.format_co2(result.grams_co2))
        self.grid_row.set_subtitle(f"{grid.g_per_kwh:.0f} g CO₂/kWh · {grid.name}, {grid.year} · Our World in Data")

    @property
    def storage_view(self) -> str:
        return self.view_keys[self.view_row.get_selected()]

    def set_storage_view(self, view: str) -> None:
        self.view_row.set_selected(self.view_keys.index(view))

    def load_storage(self) -> None:
        folders = self.window.settings.music_folders()
        listened = self.window.library.listened()
        in_background(lambda: storage_report(folders, listened), self._storage_loaded,
                      lambda e: self.total_row.set_subtitle(f"Could not measure: {e}"))

    def _storage_loaded(self, report: StorageReport) -> None:
        self.report = report
        self.show_storage()

    def show_storage(self) -> None:
        report = self.report
        if report is None:
            return
        self.total_row.set_subtitle(f"{format_size(report.total_size)} in {report.total_files} "
                                    f"file{'s' if report.total_files != 1 else ''}, "
                                    f"{len(report.folders)} folder{'s' if len(report.folders) != 1 else ''}")
        new_details = Adw.PreferencesGroup()
        view = self.storage_view
        if view == "total":
            for folder in self.window.settings.music_folders():
                size = sum(f.size for f in report.folders if f.path == folder or folder in f.path.parents)
                new_details.add(self._usage_row(short_path(folder), "Music folder", size, folder))
        elif view == "folders":
            for usage in report.folders[:MAX_ROWS]:
                new_details.add(self._usage_row(short_path(usage.path),
                                                f"{usage.files} files · {usage.plays} plays", usage.size,
                                                usage.path))
        else:
            for usage in report.files[:MAX_ROWS]:
                new_details.add(self._usage_row(usage.title, f"{usage.plays} plays · {short_path(usage.path.parent)}",
                                                usage.size, usage.path))
        listed = {"folders": len(report.folders), "files": len(report.files)}.get(view, 0)
        if listed > MAX_ROWS:
            new_details.set_description(f"The {MAX_ROWS} most listened of {listed}")
        self.storage_page.remove(self.details)
        self.storage_page.add(new_details)
        self.details = new_details

    def _usage_row(self, title: str, subtitle: str, size: int, path: Path) -> Adw.ActionRow:
        row = Adw.ActionRow(title=title, subtitle=subtitle, use_markup=False)
        row.add_suffix(Gtk.Label(label=format_size(size), css_classes=["dim-label", "numeric"]))
        button = Gtk.Button(icon_name="folder-open-symbolic", tooltip_text="Show in folder",
                            valign=Gtk.Align.CENTER, css_classes=["flat"])
        button.connect("clicked", lambda *_: self.window.show_in_folder(path))
        row.add_suffix(button)
        row.folder_button = button
        return row
