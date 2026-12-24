import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import remote_tramp


class TestCrossAppSharedRemotes(unittest.TestCase):
    def test_three_way_shared_remotes_agyfiles_agymol_agemacs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            remotes_file = Path(tmp) / "remotes.json"
            old_env = os.environ.get("AGYAPPS_REMOTES_PATH")
            os.environ["AGYAPPS_REMOTES_PATH"] = str(remotes_file)
            try:
                # 1. Simulate agymol writing a SLURM cluster profile
                remotes_file.write_text(
                    json.dumps(
                        {
                            "version": 1,
                            "remotes": [
                                {
                                    "name": "HPC",
                                    "protocol": "sshfs",
                                    "host": "hpc.edu",
                                    "user": "chem",
                                    "port": 2222,
                                    "remote_path": "/scratch/jobs",
                                    "use_slurm": True,
                                }
                            ],
                            "vpns": [],
                        }
                    ),
                    encoding="utf-8",
                )

                # 2. agemacs reads it as a Tramp suggestion
                suggestions = remote_tramp.list_tramp_suggestions(remotes_file)
                self.assertIn("/ssh:chem@hpc.edu#2222:/scratch/jobs", suggestions)

                # 3. agyfiles --worker reads it and adds a second remote
                worker_bin = Path("/home/andres/Programs/agyapps/agyfiles/target/release/agyfiles")
                if worker_bin.is_file():
                    reqs = "\n".join(
                        [
                            json.dumps({"id": 1, "method": "config.list_remotes", "params": {}}),
                            json.dumps(
                                {
                                    "id": 2,
                                    "method": "config.add_remote",
                                    "params": {
                                        "name": "lab",
                                        "host": "andres@lab.local",
                                        "remote_path": "/data",
                                        "port": 22,
                                    },
                                }
                            ),
                        ]
                    ) + "\n"
                    res = subprocess.run(
                        [str(worker_bin), "--worker"],
                        input=reqs,
                        text=True,
                        capture_output=True,
                        timeout=10,
                        check=True,
                    )
                    lines = [json.loads(ln) for ln in res.stdout.strip().splitlines() if ln.strip()]
                    self.assertTrue(lines[0]["ok"])
                    names = [p["name"] for p in lines[0]["result"]["profiles"]]
                    self.assertIn("HPC", names)
                    self.assertTrue(lines[1]["ok"])

                    # Both agemacs and remotes.json now see "lab" AND "HPC" still has use_slurm=True
                    suggestions2 = remote_tramp.list_tramp_suggestions(remotes_file)
                    self.assertTrue(any("andres@lab.local" in s for s in suggestions2))
                    raw = json.loads(remotes_file.read_text(encoding="utf-8"))
                    hpc_entry = next(r for r in raw["remotes"] if r["name"] == "HPC")
                    self.assertTrue(hpc_entry["use_slurm"])
            finally:
                if old_env is None:
                    os.environ.pop("AGYAPPS_REMOTES_PATH", None)
                else:
                    os.environ["AGYAPPS_REMOTES_PATH"] = old_env


if __name__ == "__main__":
    unittest.main()
