import json
import logging
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

from modeldb import modelrun
from modeldb.commands import runmodels


class RunModelsTest(unittest.TestCase):
    def use_patch(self, patcher):
        self.addCleanup(patcher.stop)
        return patcher.start()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.workdir = Path(tmp.name) / "run"
        self.instructions = {}
        db = SimpleNamespace(metadata={}, run_instr=self.instructions)
        for i in (1, 2):
            db.metadata[i] = SimpleNamespace(id=i)
            with ZipFile(Path(tmp.name) / f"{i}.zip", "w") as archive:
                archive.writestr("example/mosinit.hoc", "")

        def setup_logging(manager):
            manager.logger = logging.getLogger("test_runmodels")

        self.use_patch(patch.object(modelrun, "ModelDB", db))
        self.use_patch(patch.object(modelrun, "MODELS_ZIP_DIR", tmp.name))
        self.use_patch(
            patch.object(modelrun.ModelRunManager, "_setup_logging", setup_logging)
        )
        # Run the worker synchronously and avoid launching NEURON.
        pool = self.use_patch(patch.object(modelrun.multiprocessing, "Pool"))
        pool.return_value.imap_unordered.side_effect = map
        self.launch = self.use_patch(patch.object(modelrun, "run_neuron_cmds"))
        self.use_patch(
            patch.dict("sys.modules", neuron=SimpleNamespace(__version__="test"))
        )

    def test_missing_directory_is_reported_after_processing_other_models(self):
        self.instructions[1] = {"model_dir": "missing", "ignore_exit_code": True}
        with self.assertLogs("test_runmodels", "ERROR") as logs:
            with self.assertRaises(SystemExit) as error:
                runmodels([f"--workdir={self.workdir}"])
        self.assertEqual(error.exception.code, 1)
        self.assertIn("missing", logs.output[0])
        self.launch.assert_called_once()
        self.assertEqual(self.launch.call_args.args[0].id, 2)

        report = json.loads(self.workdir.with_suffix(".json").read_text())
        self.assertIn("missing", report["1"]["moderr"][0])
        self.assertEqual(
            report["0"]["Stats"]["Failed models"]["Accession numbers"], [1]
        )
        self.assertIn("run_time", report["2"])

    def test_missing_comment_fails_even_with_norun(self):
        self.instructions[1] = {"run": None}
        with self.assertLogs("test_runmodels", "ERROR") as logs:
            with self.assertRaises(SystemExit) as error:
                runmodels([f"--workdir={self.workdir}", "--norun", "1"])
        self.assertEqual(error.exception.code, 1)
        self.assertIn("comment", logs.output[0])
        self.launch.assert_not_called()

    def test_no_mod_files_and_intentional_skip_are_not_errors(self):
        self.instructions[2] = {"skip": True, "comment": "intentional"}
        runmodels([f"--workdir={self.workdir}"])
        self.launch.assert_called_once()
        report = json.loads(self.workdir.with_suffix(".json").read_text())
        self.assertEqual(report["0"]["Stats"]["Failed models"]["Count"], 0)
        self.assertTrue(report["2"]["do_not_run"])
