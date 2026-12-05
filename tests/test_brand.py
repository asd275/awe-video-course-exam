"""项目入口、显式数据目录及分发身份检查。"""
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]


class BrandTests(unittest.TestCase):
    def test_package_declares_video_course_application(self):
        value=tomllib.loads((ROOT/'pyproject.toml').read_text('utf-8'))
        self.assertEqual(value['project']['name'],'awe')
        self.assertEqual(value['project']['version'],'2.0.0')
        self.assertEqual(value['project']['authors'],[{'name':'asd275'}])
        self.assertEqual(value['project']['scripts'],{'awe':'awe.cli:main'})

    def test_explicit_home_is_respected_without_moving_existing_data(self):
        with tempfile.TemporaryDirectory() as raw:
            marker=Path(raw)/'existing-task.json';marker.write_text('{"kept":true}','utf-8')
            env={**os.environ,'AWE_HOME':raw,'PYTHONPATH':str(ROOT/'server')}
            result=subprocess.run([sys.executable,'-c','from awe import config; print(config.HOME)'],
                env=env,capture_output=True,text=True,encoding="utf-8",check=True)
            self.assertEqual(Path(result.stdout.strip()),Path(raw))
            self.assertEqual(json.loads(marker.read_text('utf-8')),{'kept':True})

    def test_default_data_home_and_license(self):
        from awe import config
        with patch.dict(os.environ,{},clear=True),patch.object(Path,'home',return_value=Path('user-profile')):
            self.assertEqual(config.data_home(),Path('user-profile/.awe'))
        self.assertIn('Copyright (c) 2026 asd275',(ROOT/'LICENSE').read_text('utf-8'))
        self.assertTrue((ROOT/'server/awe/web/lucide-license.txt').is_file())

    def test_page_and_command_load_without_optional_teacher_tools(self):
        from awe.course_web import PAGE
        from awe.app import Handler
        self.assertIn('<title>视频自动组卷 · awe</title>',PAGE)
        self.assertEqual(Handler.server_version,'awe')
        command=subprocess.run([sys.executable,'-m','awe','--help'],capture_output=True,text=True,encoding="utf-8")
        self.assertEqual(command.returncode,0);self.assertIn('web',command.stdout);self.assertIn('course',command.stdout)

    def test_readme_points_to_current_repository(self):
        readme=(ROOT/'README.md').read_text('utf-8')
        self.assertIn('https://github.com/asd275/awe-video-course-exam.git',readme)
        self.assertIn('视频自动组卷',readme)
        self.assertTrue((ROOT/'ARCHITECTURE.md').is_file())


if __name__=='__main__':unittest.main()
