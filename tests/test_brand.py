"""品牌及包名改名后，页面、工具和旧配置兼容检查。"""
import importlib
import json
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parent.parent


class BrandTests(unittest.TestCase):
    def test_package_and_console_entry_are_awe(self):
        metadata=tomllib.loads((ROOT/'pyproject.toml').read_text('utf-8'))
        self.assertEqual(metadata['project']['name'],'awe')
        self.assertEqual(metadata['project']['scripts'],{'awe':'awe.cli:main'})
        self.assertTrue((ROOT/'server/awe/__init__.py').is_file())
        self.assertFalse((ROOT/'server/jszz').exists())
    def test_new_home_takes_precedence_and_old_home_remains_readable(self):
        for env_vars,expected in [({'AWE_HOME':'new-data','JSZZ_HOME':'old-data'},'new-data'),({'JSZZ_HOME':'old-data'},'old-data'),({},'.awe')]:
            env=dict(os.environ);env.pop('AWE_HOME',None);env.pop('JSZZ_HOME',None);env.update(env_vars)
            env['PYTHONPATH']=str(ROOT/'server')
            with tempfile.TemporaryDirectory() as directory:
                code='from pathlib import Path\nfrom unittest.mock import patch\nwith patch("pathlib.Path.home",return_value=Path('+repr(directory)+')):\n    from awe import config\n    print(config.HOME)'
                result=subprocess.run([sys.executable,'-c',code],env=env,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(Path(result.stdout.strip()).name,expected)
    def test_pages_and_tool_names_use_awe(self):
        from awe.course_web import PAGE
        from awe.webui import Handler
        from awe.server import mcp,awe_status,awe_configure,awe_ocr,awe_style_check,awe_scoring_suggest
        self.assertIn('<title>视频自动组卷 · awe</title>',PAGE)
        self.assertEqual(Handler.server_version,'awe')
        for tool in (awe_status,awe_configure,awe_ocr,awe_style_check,awe_scoring_suggest):self.assertTrue(tool.__name__.startswith('awe_'))
    def test_license_and_original_source_are_preserved(self):
        self.assertIn('Copyright (c) 2026 jszz contributors',(ROOT/'LICENSE').read_text('utf-8'))
        readme=(ROOT/'README.md').read_text('utf-8')
        self.assertIn('https://github.com/asd275/awe-video-course-exam.git',readme)
        self.assertIn('https://github.com/wohongshi/jszz',readme)
        self.assertNotIn('jszz-course-paper',readme)
    def test_skill_archive_has_new_name_and_content(self):
        import zipfile
        self.assertTrue((ROOT/'awe.skill').is_file());self.assertFalse((ROOT/'jszz.skill').exists())
        with zipfile.ZipFile(ROOT/'awe.skill') as archive:
            self.assertIn('name: awe',archive.read('SKILL.md').decode())
            self.assertFalse(any('jszz' in archive.read(n).decode('utf-8') for n in archive.namelist() if n.endswith('.md')))


if __name__=='__main__':unittest.main()
