import os
import sys
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))
from services.config_service import AppInfo
from services.date_suffix_service import DateSuffixService, SuffixServiceError, parse_registry
from test_date_registry import FakeDisk, DAY
import test_settings_transfer as fixtures
from PyQt5.QtWidgets import QApplication,QMessageBox
from ui.qt_runtime import configure_qt_plugins


class ClientCopyTest(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.disk=FakeDisk();self.disk.dirs.add('/Shared')
        app=AppInfo('YadiskUploader','1.1.6','/Updates',date_suffixes_path='/Shared/dates.txt')
        self.service=DateSuffixService(app,'test-token',disk_factory=lambda:self.disk,temporary_directory=self.root)
        self.original=b'2025.12.24 Earlier\n2025.12.25 Previous\n'
        self.disk.files[self.service.path]=self.original

    def assert_clean(self):self.assertEqual(list(self.root.iterdir()),[])

    def test_existing_remote_lock_is_ignored_and_upload_reads_only_a_local_copy(self):
        self.disk.dirs.add(self.service.lock_path)
        upload=self.disk.upload;captured=[]
        def send(stream,path,**kwargs):
            local=Path(stream.name);self.assertTrue(local.is_file());self.assertIn(self.root,local.parents)
            self.assertTrue(kwargs['overwrite']);captured.append(local);upload(stream,path,**kwargs)
        with patch.object(self.disk,'upload',side_effect=send),patch.object(self.disk,'mkdir') as mkdir,patch.object(self.disk,'remove') as remove:
            self.service.save(DAY,'New',expected='Previous')
            mkdir.assert_not_called();remove.assert_not_called()
        self.assertEqual(self.service.lookup(DAY),'New')
        self.assertEqual(self.service.lookup(date(2025,12,24)),'Earlier')
        self.assertTrue(captured);self.assertFalse(captured[0].exists());self.assert_clean()

    def test_new_registry_is_created_from_local_copy_and_deleted_after_verification(self):
        self.disk.files.clear();self.service.save(DAY,'New',expected=None)
        self.assertEqual(self.service.lookup(DAY),'New');self.assert_clean()

    def test_confirmed_deletion_preserves_other_dates_and_removes_copy(self):
        self.service.save(DAY,'',expected='Previous')
        self.assertIsNone(self.service.lookup(DAY));self.assertEqual(self.service.lookup(date(2025,12,24)),'Earlier');self.assert_clean()

    def test_changed_record_after_confirmation_is_not_overwritten(self):
        self.disk.files[self.service.path]=b'2025.12.25 Changed by another device\n'
        with patch.object(self.disk,'upload') as upload:
            with self.assertRaisesRegex(SuffixServiceError,'подтвердить'):self.service.save(DAY,'New',expected='Previous')
            upload.assert_not_called()
        self.assertEqual(self.service.lookup(DAY),'Changed by another device');self.assert_clean()

    def test_record_appearing_on_a_previously_empty_date_requires_new_confirmation(self):
        with patch.object(self.disk,'upload') as upload:
            with self.assertRaises(SuffixServiceError):self.service.save(DAY,'New',expected=None)
            upload.assert_not_called()
        self.assert_clean()

    def test_updates_to_other_dates_during_operation_are_merged(self):
        original_meta=self.disk.get_meta;calls=0
        def metadata(path,**kwargs):
            nonlocal calls
            if path==self.service.path:calls+=1
            if path==self.service.path and calls==2:self.disk.files[path]+=b'2025.12.26 Added elsewhere\n'
            return original_meta(path,**kwargs)
        with patch.object(self.disk,'get_meta',side_effect=metadata):self.service.save(DAY,'New',expected='Previous')
        self.assertEqual(self.service.lookup(date(2025,12,26)),'Added elsewhere');self.assert_clean()

    def test_late_change_to_the_same_date_stops_upload(self):
        original_meta=self.disk.get_meta;calls=0
        def metadata(path,**kwargs):
            nonlocal calls
            if path==self.service.path:calls+=1
            if path==self.service.path and calls==2:self.disk.files[path]=b'2025.12.25 Late change\n'
            return original_meta(path,**kwargs)
        with patch.object(self.disk,'get_meta',side_effect=metadata),patch.object(self.disk,'upload') as upload:
            with self.assertRaises(SuffixServiceError):self.service.save(DAY,'New',expected='Previous')
            upload.assert_not_called()
        self.assert_clean()

    def test_failed_or_unverified_upload_also_removes_temporary_copy(self):
        for failure in (RuntimeError('upload failed'),None):
            with self.subTest(failure=failure),patch.object(self.disk,'upload',side_effect=failure) as upload:
                with self.assertRaises((RuntimeError,SuffixServiceError)):self.service.save(DAY,'New',expected='Previous')
            self.assertEqual(self.disk.files[self.service.path],self.original);self.assert_clean()

    def test_malformed_download_is_not_overwritten_and_leaves_no_copy(self):
        self.disk.files[self.service.path]=b'bad text'
        with patch.object(self.disk,'upload') as upload:
            with self.assertRaises(SuffixServiceError):self.service.save(DAY,'New',expected=None)
            upload.assert_not_called()
        self.assert_clean()


class RegistryConfirmationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        configure_qt_plugins();cls.app=QApplication.instance() or QApplication([])
    setUp=fixtures.SelectionAndImportUiTest.setUp

    def test_save_reads_current_record_before_asking_or_writing(self):
        self.window.registry_suffix_input.setText('New')
        with patch.object(self.window,'_start_suffix_task') as start:
            self.window._save_registry_suffix()
            self.assertEqual(start.call_args.args[0],'lookup')
            self.assertEqual(len(start.call_args_list),1)

    def test_cancel_shows_old_and_new_values_and_does_not_save(self):
        with patch('ui.main_window.QMessageBox.question',return_value=QMessageBox.Cancel) as question,patch.object(self.window,'_start_suffix_task') as start:
            self.window._confirm_registry_change(DAY,'Previous','New')
            self.assertIn('Previous',question.call_args.args[2]);self.assertIn('New',question.call_args.args[2])
            self.assertIn('25.12.2025',question.call_args.args[2]);start.assert_not_called()

    def test_ok_binds_save_to_the_confirmed_previous_value(self):
        with patch('ui.main_window.QMessageBox.question',return_value=QMessageBox.Ok),patch.object(self.window,'_start_suffix_task') as start:
            self.window._confirm_registry_change(DAY,'Previous','New')
            self.assertEqual(start.call_args.args,('save',DAY,('New','Previous')))

    def test_new_date_needs_no_replacement_confirmation(self):
        with patch('ui.main_window.QMessageBox.question') as question,patch.object(self.window,'_start_suffix_task') as start:
            self.window._confirm_registry_change(DAY,None,'New')
            question.assert_not_called();self.assertEqual(start.call_args.args,('save',DAY,('New',None)))
