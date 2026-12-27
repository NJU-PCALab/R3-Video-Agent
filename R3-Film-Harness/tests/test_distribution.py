"""Exercise the published installer, offline example and host checks in a private home."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
HARNESS = ROOT / "harness"


class Distribution(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory(prefix="film harness ")
        self.addCleanup(sandbox.cleanup)
        self.home = Path(sandbox.name)
        self.env = dict(HOME=str(self.home), PATH=os.environ["PATH"], PYTHONUTF8="1",
                        CODEX_HOME=str(self.home / "client"))
        self.link = self.home / "client" / "skills" / "r3-film"
        self.project = self.home / "one scene"
        self.script = HARNESS / "scripts" / "film.py"

    def run_cli(self, *args, expected=0):
        p = subprocess.run([sys.executable, "-B", "-S", *args], cwd=self.home, env=self.env,
                           capture_output=True, text=True, encoding="utf-8", timeout=15)
        self.assertEqual(p.returncode, expected, p.stderr + p.stdout)
        self.assertNotIn("Traceback", p.stderr)
        return p.stdout

    def assert_entry(self):
        entry = self.link / "SKILL.md"
        self.assertTrue(entry.is_file())
        self.assertFalse(entry.is_symlink())
        self.assertEqual(entry.read_bytes(), (HARNESS / "HARNESS.md").read_bytes())

    def test_repair_symlink_entry(self):
        self.link.mkdir(parents=True)
        (self.link / "SKILL.md").symlink_to(HARNESS / "HARNESS.md")
        for name in ("agents", "assets", "references", "renderer", "scripts"):
            (self.link / name).symlink_to(HARNESS / name, target_is_directory=True)
        self.run_cli(ROOT / "install.py")
        self.assert_entry()
        self.run_cli(ROOT / "install.py", "--remove")
        self.assertFalse(self.link.exists())
        self.assertTrue((HARNESS / "HARNESS.md").is_file())

    def test_refresh_source_but_keep_user_edits(self):
        repo = self.home / "checkout"
        shutil.copytree(HARNESS, repo / "harness")
        installer = shutil.copyfile(ROOT / "install.py", repo / "install.py")
        self.run_cli(installer)
        source = repo / "harness" / "HARNESS.md"
        source.write_bytes(source.read_bytes() + b"\nUpdated guide\n")
        self.run_cli(installer)
        entry = self.link / "SKILL.md"
        self.assertEqual(entry.read_bytes(), source.read_bytes())
        entry.write_text("local edits")
        for options in ((), ("--remove",)):
            self.run_cli(installer, *options, expected=1)
            self.assertEqual(entry.read_text(), "local edits")
        self.assertTrue(source.read_bytes().endswith(b"Updated guide\n"))

    def test_foreign_directory_link_survives(self):
        other = self.home / "other checkout" / "skills" / "r3-film"
        other.mkdir(parents=True)
        self.link.parent.mkdir(parents=True)
        self.link.symlink_to(other, target_is_directory=True)
        for options in ((), ("--remove",)):
            self.run_cli(ROOT / "install.py", *options, expected=1)
            self.assertEqual(self.link.resolve(), other.resolve())

    def test_install_and_plan_without_packages(self):
        for _ in range(2):
            self.run_cli(ROOT / "install.py")
        self.assert_entry()
        for name in ("agents", "assets", "references", "renderer", "scripts"):
            self.assertEqual((self.link / name).resolve(), HARNESS / name)
        cli = (self.link / "scripts" / "film.py", self.project)
        self.run_cli(*cli, "init")
        self.run_cli(*cli, "plan")
        timing = json.loads(self.run_cli(*cli, "story", "--turns"))["timing"]
        self.assertEqual((timing["shots"], timing["planned_s"], timing["lines"]), (3, 9, 1))
        plan = json.loads((self.project / "board.json").read_text(encoding="utf-8"))
        self.assertEqual(plan[0]["images"], ["yan", "shop"])
        self.assertIn("[Shot 3]", plan[0]["prompt"])
        self.assertTrue((self.project / "board.html").is_file())
        for name in ("images", "takes", "voices"):
            self.assertFalse((self.project / name).exists())
        self.run_cli(ROOT / "install.py", "--remove")
        self.assertFalse(self.link.exists())
        self.assertTrue((self.project / "film.json").exists())

    def test_upgrade_only_our_legacy_link(self):
        self.link.parent.mkdir(parents=True)
        self.link.symlink_to(ROOT / "skills" / "r3-film", target_is_directory=True)
        self.run_cli(ROOT / "install.py")
        self.assert_entry()
        marker = self.link / "notes.txt"
        marker.write_text("keep")
        self.run_cli(ROOT / "install.py", "--remove", expected=1)
        self.assertEqual(marker.read_text(), "keep")

    def test_foreign_installation_survives(self):
        self.link.mkdir(parents=True)
        marker = self.link / "SKILL.md"
        marker.write_text("other")
        for options in ((), ("--remove",)):
            self.run_cli(ROOT / "install.py", *options, expected=1)
            self.assertEqual(marker.read_text(), "other")

    def test_bad_profiles_are_actionable_without_echoing_private_data(self):
        file = self.home / "config.json"
        self.env["R3_RUNTIME"] = str(file)
        for config in ("{", "[]", '{"owner":"private-value"}', '{"image":null}'):
            file.write_text(config)
            output = self.run_cli(self.script, self.project, "doctor", expected=2)
            self.assertIn("runtime.example.json", output)
            self.assertNotIn("private-value", output)

    def test_doctor_checks_worker_layout_without_executing_models(self):
        # A private PATH lets this test run on a CPU-only computer.
        for name in ("ffprobe", "ffmpeg", "nvidia-smi"):
            (self.home / name).symlink_to(sys.executable)
        self.env["PATH"] = str(self.home)
        cfg = json.loads((HARNESS / "assets/runtime.example.json").read_text())
        ref = self.home / "Ref2VA"
        ref.mkdir()
        adapter = self.home / "adapter.safetensors"
        adapter.touch()
        cfg["image"].update(python=sys.executable, model_path=str(self.home))
        cfg["video"].update(diffsynth_python=sys.executable, diffsynth_project=str(self.home),
                            ref2va_weights=str(ref), pika_ref2va_lora_path=str(adapter))
        config = self.home / "runtime.json"
        config.write_text(json.dumps(cfg))
        self.env["R3_RUNTIME"] = str(config)
        cli = (self.script, self.project, "doctor")
        out = self.run_cli(*cli, expected=2)
        self.assertIn("model_index.json", out)
        self.assertIn("Ref2VA/processor", out)
        (self.home / "model_index.json").write_text('{"_class_name":"QwenImage21Pipeline"}')
        (ref / "processor").mkdir()
        for name in ("video_vae/source/model.safetensors", "audio_vae/model.safetensors",
                     "transformer/model-1.safetensors", "text_encoder/model-1.safetensors"):
            path = ref / name
            path.parent.mkdir(parents=True)
            path.touch()
        self.assertIn("models not loaded", self.run_cli(*cli))
        cfg["image"]["python"] = str(self.home)
        config.write_text(json.dumps(cfg))
        self.assertIn("image.python", self.run_cli(*cli, expected=2))
