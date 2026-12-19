# provider_update.py — update-from-URL, version recording and image
# Released under the GNU GPL-3.0 — see the repo's LICENSE for terms.
# metadata.

import logging
import os

from . import elf, extractor, updaters
from .desktop_entry import DesktopEntry
from .ini_config import Config
from .install_writes import _atomic_install, _install_lock
from .provider_install import (_backup_artifact, _discard_backup,
                               _restore_artifact)
from .provider_types import (AppImageListElement, AppImageUpdateLogic,
                             InternalError, _HASH_SUFFIX_RE)


class UpdateMixin:
    def apply_release_version(self, el: AppImageListElement,
                              version: str) -> bool:
        """Record a release tag as the app's version when the downloaded
        AppImage does not embed one.

        `X-AppImage-Version` is the only version source (see
        _get_app_version), and plenty of real AppImages ship without it,
        so their release tag is the only version information there is.
        `--integrate` and `update_from_url` both call this before
        install_file, so the `Name (version)` suffix and the reported
        current_version describe the release actually installed.

        Never overrides a version the image states itself and never
        invents one: a blank tag is a no-op."""
        version = (version or '').strip()
        if not version:
            return False
        extracted = el.extracted or self._load_appimage_metadata(el)
        entry = extracted.desktop_entry if extracted else None
        if entry is None or entry.get('X-AppImage-Version'):
            return False
        entry.set_custom('X-AppImage-Version', version)
        if el.desktop_entry is not None and el.desktop_entry is not entry:
            el.desktop_entry.set_custom('X-AppImage-Version', version)
        el.version = version
        return True

    def apply_version_to_installed(self, el: AppImageListElement,
                                    version: str) -> bool:
        """Record a release tag on an ALREADY integrated app that states no
        version of its own.

        Re-integrating the same URL is a no-op, so an app carrying no
        X-AppImage-Version would keep its blank version until a newer
        release arrived. When the pasted URL names a tag, write it into the
        installed desktop entry: metadata only, the AppImage is untouched.
        A leftover GearLever md5 suffix in the display Name is cleaned off
        at the same time so the launcher and the panel agree."""
        version = (version or '').strip()
        if not version:
            return False
        # `el` is the temp download whose file_path is_installed() just
        # pointed at the managed copy; the installed element is the one that
        # carries the desktop entry / desktop file path.
        installed = next((a for a in self.list_installed()
                          if a.file_path == el.file_path), None)
        if installed is None or not installed.desktop_entry \
                or not installed.desktop_file_path:
            return False
        if installed.desktop_entry.get('X-AppImage-Version'):
            return False
        entry = DesktopEntry(path=installed.desktop_file_path)
        entry.set_custom('X-AppImage-Version', version)
        name = entry.getName()
        match = _HASH_SUFFIX_RE.match(name)
        if match:
            entry.Name.default_text = match.group(1).rstrip()
        entry.write_file(installed.desktop_file_path)
        installed.desktop_entry = DesktopEntry(path=installed.desktop_file_path)
        installed.name = installed.desktop_entry.getName()
        installed.version = installed.desktop_entry.get('X-AppImage-Version')
        # the caller reports THIS element
        el.desktop_entry = installed.desktop_entry
        el.desktop_file_path = installed.desktop_file_path
        el.name = installed.name
        el.version = installed.version
        return True

    def _replace_dwarfs_payload(self, el: AppImageListElement,
                                update_file_path: str, version: str,
                                keep_both: bool = False,
                                before_replace=None) -> AppImageListElement:
        """Replace a DwarFS AppImage's payload in place.

        DwarFS metadata is unreadable by the stdlib extractor, so the
        installed app's desktop entry is the source of truth and the
        downloaded AppImage is never executed. `--keep-both` is refused
        before any write because the new desktop entry's name cannot be
        derived from an unreadable payload.

        The payload, desktop entry version and apps.ini record are one
        transaction under the plugin-wide install lock: any failure
        restores every artifact and the element attributes. A release
        with no version keeps the desktop entry byte-for-byte unchanged."""
        if keep_both:
            raise InternalError(
                'DwarFS metadata is unreadable for this AppImage, so a '
                '--keep-both update is not available for it')
        if not el.file_path:
            raise InternalError(
                'Could not resolve the AppImage path to replace')
        desktop_path = el.desktop_file_path
        if not desktop_path or not os.path.isfile(desktop_path):
            raise InternalError(
                'The installed desktop entry is needed to update this '
                'AppImage but cannot be found')

        with _install_lock():
            try:
                entry = DesktopEntry(path=desktop_path)
            except OSError as e:
                raise InternalError(
                    f'Could not read the installed desktop entry: {e}') from e

            clean_version = (version or '').strip()
            desktop_changed = False
            if clean_version:
                if entry.get('X-AppImage-Version') != clean_version:
                    entry.set_custom('X-AppImage-Version', clean_version)
                    desktop_changed = True
            else:
                logging.warning(
                    '%s: DwarFS update has no release version; keeping the '
                    'existing desktop entry version', el.file_path)

            appimage_backup = desktop_backup = None
            try:
                appimage_backup = _backup_artifact(el.file_path)
                desktop_backup = _backup_artifact(desktop_path)
                config_snapshot = Config.snapshot_app_config(el)
                app_config = dict(config_snapshot.get('app') or {})
                original_state = {
                    'desktop_entry': el.desktop_entry,
                    'version': el.version,
                    'name': el.name,
                    'size': el.size,
                    'update_logic': el.update_logic,
                    'updating_from': el.updating_from,
                    'trusted': el.trusted,
                }
                payload_written = desktop_written = config_attempted = False
                try:
                    _atomic_install(update_file_path, el.file_path, 0o755,
                                    before_replace=before_replace)
                    payload_written = True
                    if desktop_changed:
                        entry.write_file(desktop_path)
                        desktop_written = True
                    el.desktop_entry = DesktopEntry(path=desktop_path)
                    el.version = el.desktop_entry.get(
                        'X-AppImage-Version') or el.version
                    el.name = el.desktop_entry.getName() or el.name
                    if app_config:
                        updated = dict(app_config)
                        updated['version'] = el.desktop_entry.get(
                            'X-AppImage-Version') or ''
                        if updated != app_config:
                            config_attempted = True
                            Config.set_app_config(el, updated)
                    el.size = os.stat(el.file_path).st_size
                    el.update_logic = AppImageUpdateLogic.REPLACE
                    el.updating_from = None
                    return el
                except BaseException:
                    if config_attempted:
                        try:
                            Config.restore_app_config(el, config_snapshot)
                        except Exception as e:
                            logging.warning(
                                'rollback: could not restore apps.ini: %s', e)
                    if desktop_written:
                        _restore_artifact(desktop_path, desktop_backup)
                    if payload_written:
                        _restore_artifact(el.file_path, appimage_backup)
                    for attr, value in original_state.items():
                        setattr(el, attr, value)
                    raise
            finally:
                if appimage_backup is not None:
                    _discard_backup(appimage_backup)
                if desktop_backup is not None:
                    _discard_backup(desktop_backup)

    def update_from_url(self, manager, el: AppImageListElement,
                        keep_both=False, progress_cb=None,
                        before_replace=None) -> AppImageListElement:
        """Download an update through `manager` and install it over `el`.

        Ported from AppImageProvider.update_from_url with plain paths and
        an optional progress_cb(fraction). Deviations:
          * the download lands in a temp dir from
            extractor.new_temp_dir('appimage-update-'), which the shared
            update core removes right after the call; the global
            cleanup_temp_dirs() wipe stays in main.py's process-exit
            backstop;
          * `keep_both` lets the caller pick AppImageUpdateLogic.KEEP,
            where upstream's CLI path always installs with REPLACE;
          * on success we only clear updating_from here; update_logic is
            left set so callers can tell KEEP from REPLACE installs;
          * `before_replace` is handed to install_file: the running-app
            grant needs one hook immediately before the atomic replace;
          * a DwarFS payload is detected from its ELF header and updated
            in place through _replace_dwarfs_payload (same lock, version
            sync and rollback, never executed); an unsupported DwarFS
            format major version is refused before any write;
          * SquashFS images keep the existing extract-and-install path.
        Raises InternalError when the download is not an AppImage or its
        DwarFS format version is unsupported."""
        dest_dir = extractor.new_temp_dir(prefix='appimage-update-')
        # An update is the strict path: a source that cannot prove its
        # artifact is refused before any byte is downloaded.
        update_file_path = manager.fetch(dest_dir, updaters.POLICY_STRICT,
                                         progress_cb,
                                         is_appimage=self.can_install_file)

        header = elf.read_dwarfs_header(update_file_path)
        if header is not None \
                and header[0] not in elf.SUPPORTED_DWARFS_MAJORS:
            raise InternalError(
                f'DwarFS format version {header[0]}.{header[1]} is not '
                'supported')

        if not self.can_install_file(update_file_path):
            raise InternalError('The downloaded file is not a valid AppImage, '
                                'please check if the provided URL is correct')

        version = getattr(manager, 'available_version', '')
        if header is not None:
            logging.warning(
                '%s: DwarFS payload detected; updating in place using '
                'the installed desktop entry', el.file_path)
            return self._replace_dwarfs_payload(
                el, update_file_path, version, keep_both=keep_both,
                before_replace=before_replace)

        list_element = self.create_list_element_from_file(update_file_path,
                                                          return_new_el=True)

        list_element.update_logic = (AppImageUpdateLogic.KEEP if keep_both
                                     else AppImageUpdateLogic.REPLACE)
        list_element.updating_from = el
        # The manager knows the release it downloaded: use its tag as the
        # version when the image carries none of its own.
        self.apply_release_version(list_element, version)
        self.install_file(list_element, before_replace=before_replace)

        if keep_both:
            # The new copy is a separate apps.ini section (keyed by its
            # path), so the old app's update source must be copied too or
            # the next --update on the new copy has no update method.
            old_update_config = Config.get_app_update_config(el)
            manager_name = old_update_config.get('manager', '')
            if manager_name:
                Config.set_app_update_config(
                    list_element, manager_name,
                    {k: v for k, v in old_update_config.items()
                     if k != 'manager'})

        list_element.updating_from = None

        # report the name/version as actually installed (the raw name is
        # the downloaded file's basename, e.g. 'update'; cmd_integrate
        # applies the same re-read after install_file)
        if list_element.desktop_entry:
            list_element.name = list_element.desktop_entry.getName()
            list_element.version = list_element.desktop_entry.get(
                'X-AppImage-Version')

        return list_element

    def _get_app_version(self, extracted_appimage=None,
                         desktop_entry: DesktopEntry = None):
        """The app's real version: X-AppImage-Version only.

        GearLever's md5 fallback is deliberately gone: it is a hash, not a
        version, and it used to leak into the desktop entry's Name where
        the launcher and the panel showed it as the version. An image that
        ships no X-AppImage-Version has no version."""
        if not desktop_entry:
            desktop_entry = extracted_appimage.desktop_entry \
                if extracted_appimage else None

        if desktop_entry:
            return desktop_entry.get('X-AppImage-Version', '') or ''
        return ''

    def _load_appimage_metadata(self, el: AppImageListElement) -> extractor.ExtractedAppImage:
        if el.extracted:
            return el.extracted

        result = extractor.load_appimage_metadata(el.file_path)
        el.extracted = result
        el.desktop_entry = result.desktop_entry
        return result
