import io
import sys
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from dataclasses import replace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))
import yadisk

from core.file_selection import select_explicit_files, NoMatchingFiles
from services.config_service import ConfigService, parse_routing, ConfigError
from services.date_suffix_service import DateSuffixService, parse_registry, serialize_registry, SuffixServiceError, folder_plans

DAY=date(2025,12,25)


class FakeDisk:
    def __init__(self):
        self.files={}
        self.dirs={"/","/Программы","/Программы/YadiskUploader"}
        self.moves=[]
    def __enter__(self):return self
    def __exit__(self,*args):pass
    def get_meta(self,path,**kwargs):
        if path in self.dirs:return SimpleNamespace(type="dir", size=0)
        if path not in self.files:raise yadisk.exceptions.PathNotFoundError("missing")
        return SimpleNamespace(size=len(self.files[path]),type="file")
    def download(self,path,file,**kwargs):file.write(self.files[path])
    def mkdir(self,path,**kwargs):
        if path in self.dirs:raise yadisk.exceptions.PathExistsError("exists")
        self.dirs.add(path)
    def upload(self,stream,path,**kwargs):self.files[path]=stream.read()
    def remove(self,path,**kwargs):self.dirs.remove(path)
    def listdir(self,path):
        if path not in self.dirs:raise yadisk.exceptions.PathNotFoundError("missing")
        prefix=path.rstrip("/")+"/"
        for name in sorted(self.dirs|set(self.files)):
            if name.startswith(prefix) and "/" not in name[len(prefix):] and name!=path:
                yield SimpleNamespace(name=name[len(prefix):],type="dir" if name in self.dirs else "file")
    def move(self,source,target,**kwargs):
        assert kwargs["overwrite"] is False
        self.moves.append((source,target))
        self.dirs.remove(source);self.dirs.add(target)


class SharedRegistryTest(unittest.TestCase):
    def setUp(self):
        self.config=ConfigService().load()
        self.config=replace(self.config,app=replace(self.config.app,date_suffixes_path="/Программы/YadiskUploader/YadiskUploader_date_suffixes.txt"))
        self.disk=FakeDisk()
        self.service=DateSuffixService(self.config.app,"test",disk_factory=lambda:self.disk)
    def test_flag_default_and_alias(self):
        self.assertFalse(self.config.ask_date_suffix)
        raw={"question":"q","options":[{"id":"test","label":"A","yadisk_path":"/archive/<year>/<date>/photos","extensions":[".jpg"]}]}
        parsed=parse_routing(raw)
        self.assertFalse(parsed.ask_date_suffix)
        self.assertEqual(parsed.destinations[0].resolve_path(DAY,"Праздник"),"/archive/2025/2025.12.25 Праздник/photos")
        self.assertTrue(parse_routing({**raw,"ask_date_suffix":True}).ask_date_suffix)
        with self.assertRaises(ConfigError):parse_routing({**raw,"ask_date_suffix":"false"})
    def test_shared_text_and_preserve_other_dates(self):
        self.assertEqual(self.service.path,"/Программы/YadiskUploader/YadiskUploader_date_suffixes.txt")
        self.assertIsNone(self.service.lookup(DAY))
        self.service.save(DAY,"Рождество")
        self.service.save(date(2026,1,1),"Новый год")
        self.service.save(DAY,"С участием гостей")
        self.assertEqual(self.service.lookup(DAY),"С участием гостей")
        self.assertEqual(self.service.lookup(date(2026,1,1)),"Новый год")
        self.assertIn("2025.12.25 С участием гостей",self.disk.files[self.service.path].decode())
        self.assertNotIn(self.service.lock_path,self.disk.dirs)
        self.service.save(DAY,"")
        self.assertIsNone(self.service.lookup(DAY))
    def test_lock_and_invalid_registry_are_not_overwritten(self):
        self.disk.dirs.add(self.service.lock_path)
        self.service.save(DAY,"Праздник")
        self.assertIn(self.service.path,self.disk.files)
        self.disk.dirs.remove(self.service.lock_path)
        self.disk.files[self.service.path]=b"malformed"
        with self.assertRaises(SuffixServiceError):self.service.save(DAY,"Праздник")
        self.assertEqual(self.disk.files[self.service.path],b"malformed")
        self.assertNotIn(self.service.lock_path,self.disk.dirs)
    def test_exact_date_folder_only_and_deduplication(self):
        self.service.save(DAY,"Рождество")
        parent="/Медиатека/Богослужения/2025"
        old=parent+"/2025.12.25 Другая"
        target=parent+"/2025.12.25 Рождество"
        self.disk.dirs.update([parent,old,old+"/Фото",old+"/Исходники",old+"/Видео",parent+"/2025.12.24",parent+"/2025.12.250"])
        report=self.service.inspect(DAY,self.config.destinations)
        self.assertEqual([(m.source,m.target,m.conflict) for m in report.matches],[(old,target,False)])
        self.assertEqual(len(folder_plans(self.config.destinations,DAY,"Рождество")),1)
        self.service.rename(DAY,self.config.destinations,report.matches[0])
        self.assertEqual(self.disk.moves,[(old,target)])
    def test_collision_and_stale_record_prevent_rename(self):
        self.service.save(DAY,"Рождество")
        parent="/Медиатека/Богослужения/2025"
        old=parent+"/2025.12.25"
        target=parent+"/2025.12.25 Рождество"
        self.disk.dirs.update([parent,old,target])
        report=self.service.inspect(DAY,self.config.destinations)
        conflict=next(m for m in report.matches if m.source==old)
        self.assertTrue(conflict.conflict)
        with self.assertRaises(SuffixServiceError):self.service.rename(DAY,self.config.destinations,conflict)
        self.disk.dirs.remove(target)
        stale=self.service.inspect(DAY,self.config.destinations).matches[0]
        self.service.save(DAY,"Новое")
        with self.assertRaises(SuffixServiceError):self.service.rename(DAY,self.config.destinations,stale)
        self.assertEqual(self.disk.moves,[])

    def test_missing_parent_is_error_and_is_not_created(self):
        self.disk.dirs.remove("/Программы/YadiskUploader")
        before=set(self.disk.dirs)
        with self.assertRaisesRegex(SuffixServiceError, "Папка.*не найдена"):
            self.service.save(DAY,"Праздник")
        with self.assertRaises(SuffixServiceError):self.service.lookup(DAY)
        self.assertEqual(self.disk.dirs,before)
        self.assertEqual(self.disk.files,{})

    def test_file_instead_of_parent_is_error(self):
        parent="/Программы/YadiskUploader"
        self.disk.dirs.remove(parent);self.disk.files[parent]=b"file"
        with self.assertRaisesRegex(SuffixServiceError,"Вместо папки"):
            self.service.save(DAY,"Праздник")
        self.assertNotIn(self.service.lock_path,self.disk.dirs)

    def test_explicit_json_path_is_shared_and_validated(self):
        from services.config_service import parse_app_info
        app=parse_app_info({"name":"Uploader","version":"1.0.0","update_path":"/Updates", "date_suffixes_path":"/Shared/Приписки.txt"})
        service=DateSuffixService(app,"test",disk_factory=lambda:self.disk)
        self.disk.dirs.add("/Shared")
        service.save(DAY,"Праздник")
        self.assertEqual(service.path,"/Shared/Приписки.txt")
        self.assertEqual(service.lookup(DAY),"Праздник")
        for path in ("relative.txt","/Shared/","/Shared/.txt","/Shared/../a.txt","/Shared/a.json","/Shared/a\nb.txt"):
            with self.subTest(path=path),self.assertRaises(ConfigError):
                parse_app_info({"name":"Uploader","version":"1","update_path":"/Updates","date_suffixes_path":path})

    def test_failed_write_releases_lock(self):
        with patch.object(self.disk,"upload",side_effect=RuntimeError("write failed")):
            with self.assertRaisesRegex(RuntimeError,"write failed"):self.service.save(DAY,"Праздник")
        self.assertNotIn(self.service.lock_path,self.disk.dirs)
        self.assertNotIn(self.service.path,self.disk.files)

    def test_silently_lost_write_is_not_reported_as_success(self):
        with patch.object(self.disk,"upload",return_value=None):
            with self.assertRaises(SuffixServiceError):self.service.save(DAY,"Праздник")
        self.assertNotIn(self.service.lock_path,self.disk.dirs)


class ExplicitFilesTest(unittest.TestCase):
    def test_only_selected_matching_files(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name in ("selected.JPG","neighbor.jpg","movie.mp4"):(root/name).write_bytes(b"x")
            selected=select_explicit_files((root/"selected.JPG",root/"movie.mp4"),(".jpg",))
            self.assertEqual(selected,[root/"selected.JPG"])
            with self.assertRaises(NoMatchingFiles):select_explicit_files((root/"movie.mp4",),(".jpg",))


if __name__=="__main__":unittest.main()
