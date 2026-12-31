"""The reference recorder inside a published image (tools/recorder/in_image.sh), and the workflow that compares such a
recording with a plain checkout's (.github/workflows/recorder.yml). There is no Docker here: a stand-in on the PATH
notes the command it is given and, for one test, carries it out with the three mounted folders in their own places. And
what 0.4.0, the server in that image, lacks of what a case uses."""
import gzip, hashlib, json, os, re, shutil, stat, subprocess, sys, tempfile, unittest

from test_recorder_record import ROOT, Temp, made, recorded, value

try:
    import yaml
except ImportError:   # not a skip: workflow() fails, saying how to fix it
    yaml = None

SCRIPT = os.path.join(ROOT, "tools", "recorder", "in_image.sh")
DIGEST = "sha256:" + "0123456789abcdef" * 4
IMAGE = "ghcr.io/example/app@" + DIGEST
CASE = "upload/ccda/maple-grove-ccd"
_DOCKER = '''#!{python}
import json, os, subprocess, sys
args = sys.argv[1:]
with open({calls!r}, "a", encoding="utf-8") as f:
    f.write(json.dumps(args) + "\\n")
if not {carry_out!r}:
    sys.exit(7)
mounts = [args[i + 1].split(":") for i, a in enumerate(args) if a == "-v"]
places = [("/app", {root!r})] + [(m[1], m[0]) for m in mounts]
def here(arg):
    for inside, outside in places:
        if arg == inside or arg.startswith(inside + "/"):
            return outside + arg[len(inside):]
    return arg
image = next(i for i, a in enumerate(args) if "@sha256:" in a)
sys.exit(subprocess.run([sys.executable, *map(here, args[image + 1:])]).returncode)
'''


class Image(Temp):
    def run_script(self, *args, carry_out=False, script=SCRIPT, cwd=None):
        """in_image.sh run with a stand-in docker: (its CompletedProcess, the arguments of each docker command)."""
        calls, folder = self.path("calls"), self.path("bin")
        os.makedirs(folder, exist_ok=True)
        docker = os.path.join(folder, "docker")
        with open(docker, "w", encoding="utf-8") as f:
            f.write(_DOCKER.format(python=sys.executable, calls=calls, carry_out=carry_out, root=ROOT))
        os.chmod(docker, stat.S_IRWXU)
        env = dict(os.environ, PATH=folder + os.pathsep + os.environ["PATH"])
        run = subprocess.run(["bash", script, *args], env=env, cwd=cwd, capture_output=True, text=True, timeout=600)
        if not os.path.exists(calls):
            return run, []
        with open(calls, encoding="utf-8") as f:
            return run, [json.loads(line) for line in f]

    def refused(self, words, *args, **kwargs):
        run, calls = self.run_script(*args, **kwargs)
        self.assertEqual((run.returncode, calls), (2, []), args)
        self.assertIn(words, run.stderr, args)

    def test_only_an_image_named_by_its_digest(self):
        for image in ("ghcr.io/example/app", "ghcr.io/example/app:0.4.0", "ghcr.io/example/app@sha256:", "@" + DIGEST,
                      "ghcr.io/example/app@" + DIGEST[:-1], IMAGE + "0", IMAGE.replace("a", "A"), "--privileged@" + DIGEST,
                      "app --privileged@" + DIGEST, IMAGE + "\n--privileged", ""):
            self.refused("@sha256:", image, self.path("out"))
        self.assertFalse(os.path.exists(self.path("out")))
        self.refused("in_image.sh IMAGE@sha256:DIGEST OUT")
        self.refused("in_image.sh IMAGE@sha256:DIGEST OUT", IMAGE)

    def test_the_command(self):
        run, calls = self.run_script(IMAGE, self.path("out"))
        self.assertEqual(run.returncode, 7)   # docker's own, passed on
        user = f"{os.getuid()}:{os.getgid()}"
        self.assertEqual(calls, [[
            "run", "--rm", "--network", "none", "--read-only", "--tmpfs", "/tmp", "--user", user,
            "--entrypoint", "python3", "-v", f"{ROOT}:/repo:ro", "-v", f"{os.path.realpath(self.path('out'))}:/out",
            "-v", f"{os.path.realpath(self.path('out.inputs'))}:/out.inputs", IMAGE, "-I", "-B", "/repo/tools/recorder/record.py",
            "--code", "/app", "--fixtures", "/repo/tests/fixtures", "--out", "/out"]])
        self.assertEqual(os.listdir(self.path("out")), [])   # there before Docker would make it, as root
        self.assertEqual(os.listdir(self.path("out.inputs")), [])

    def test_record_pys_own_arguments_come_after_the_image_and_change_no_folder(self):
        _, calls = self.run_script(IMAGE, self.path("out"), "--case", "a b*", "--code", "/elsewhere")
        self.assertEqual(calls[0][calls[0].index(IMAGE) + 1:],
                         ["-I", "-B", "/repo/tools/recorder/record.py", "--case", "a b*", "--code", "/elsewhere",
                          "--code", "/app", "--fixtures", "/repo/tests/fixtures", "--out", "/out"])   # the last one counts

    def test_the_folder_for_the_recording(self):
        os.makedirs(self.path("full", "x"))
        self.refused("isn't an empty folder", IMAGE, self.path("full"))
        with open(self.path("file"), "w", encoding="utf-8"):
            pass
        self.refused("isn't an empty folder", IMAGE, self.path("file"))
        self.refused("a colon", IMAGE, self.path("out:/etc"))   # it would name another place in the container
        self.assertFalse(os.path.exists(self.path("out:")))
        os.makedirs(self.path("odd:repo", "tools", "recorder"))
        shutil.copy(SCRIPT, self.path("odd:repo", "tools", "recorder"))
        self.refused("a colon", IMAGE, self.path("out"), script=self.path("odd:repo", "tools", "recorder", "in_image.sh"))
        _, calls = self.run_script(IMAGE, "-out", cwd=self.tmp)   # a relative one, which Docker would take for a volume
        self.assertIn(f"{os.path.realpath(self.path('-out'))}:/out", calls[0])
        _, calls = self.run_script(IMAGE, "-", cwd=self.tmp)   # not cd's word for the folder before
        self.assertIn(f"{os.path.realpath(self.path('-'))}:/out", calls[-1])
        os.makedirs(self.path("here"))
        run, again = self.run_script(IMAGE, "", cwd=self.path("here"))   # no name isn't the folder one is in
        self.assertEqual((run.returncode, again), (2, calls))

    def test_the_folder_for_the_inputs(self):
        os.makedirs(self.path("full.inputs", "x"))
        self.refused("full.inputs is there already and isn't an empty folder", IMAGE, self.path("full"))
        with open(self.path("file.inputs"), "w", encoding="utf-8"):
            pass
        self.refused("file.inputs is there already and isn't an empty folder", IMAGE, self.path("file"))
        os.makedirs(self.path("odd:name"))
        os.symlink(self.path("odd:name"), self.path("linked.inputs"))
        self.refused("a colon", IMAGE, self.path("linked"))
        _, calls = self.run_script(IMAGE, self.path("slash") + "/")   # beside the folder, never inside it
        self.assertIn(f"{os.path.realpath(self.path('slash.inputs'))}:/out.inputs", calls[0])

    def test_the_folder_a_startup_case_starts_on_is_kept(self):
        out, case = self.path("out"), "startup/repair-encryption"
        run, _ = self.run_script(IMAGE, out, "--case", case, "--layer", "startup", "--any-versions", carry_out=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        with gzip.open(os.path.join(out + ".inputs", "repair-encryption.tar.gz"), "rb") as f:
            packed = f.read()
        self.assertEqual(hashlib.sha256(packed).hexdigest(), value(out, case, "startup")["before"]["input"]["sha256"])

    def test_the_command_records(self):
        out = self.path("out")
        run, _ = self.run_script(IMAGE, out, "--case", CASE, "--layer", "review", "--any-versions", carry_out=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(value(out, CASE, "review")["saved"]["state"], "done")
        self.assertTrue(value(out, ".", "made")["done"])


class OlderServer(Temp):
    """0.4.0's med_reminders has no earlier() and no after_kept(), and its logged_today() takes none (#2137)."""

    def code(self, name, change):
        """A copy of this checkout's server, change added to its med_reminders.py."""
        code = self.path(name)
        for folder in ("server", "demo"):
            shutil.copytree(os.path.join(ROOT, folder), os.path.join(code, folder), ignore=shutil.ignore_patterns("__pycache__"))
        for file in made.ROOT_JSON + ("requirements.txt",):
            if os.path.exists(os.path.join(ROOT, file)):
                shutil.copy(os.path.join(ROOT, file), code)
        with open(os.path.join(code, "server", "med_reminders.py"), "a", encoding="utf-8") as f:
            f.write("\n\n" + change)
        return code

    def test_a_line_changed_once_is_recorded_the_same_from_either(self):
        """made/reminders changes a line once, with no earlier change for the newer functions to find: what 0.4.0's route
        does is then what this one does. made/changed-again isn't compared: it changes a line again on the day it was
        changed, which 0.4.0 does otherwise."""
        older = self.code("code", "del earlier, after_kept\n_newer = logged_today\n\n\n"
                                  "def logged_today(db, pid, was, today, meds, sent):\n"
                                  "    return _newer(db, pid, was, today, meds, sent)\n")
        outs = [self.path("now"), self.path("older")]
        for out, code in zip(outs, (ROOT, older)):
            run = recorded(out, "--case", "made/reminders", code=code)
            self.assertEqual(run.returncode, 0, run.stderr)
        for layer in ("reminders", "rows"):
            now, then = (value(out, "made/reminders", layer) for out in outs)
            self.assertTrue(now)
            self.assertEqual(now, then, layer)

    def test_what_the_newer_functions_find_is_in_a_recording(self):
        """made/changed-again: with earlier() finding nothing, both layers differ."""
        nothing = self.code("code", "def earlier(db, pid, rid, was):\n    return []\n")
        outs = [self.path("now"), self.path("nothing")]
        for out, code in zip(outs, (ROOT, nothing)):
            run = recorded(out, "--case", "made/changed-again", code=code)
            self.assertEqual(run.returncode, 0, run.stderr)
        for layer in ("reminders", "rows"):
            now, then = (value(out, "made/changed-again", layer) for out in outs)
            self.assertNotEqual(now, then, layer)

    def test_a_server_with_one_of_the_two_is_refused(self):
        for name in ("earlier", "after_kept"):
            out = self.path("out-" + name)
            run = recorded(out, "--case", "made/reminders", "--layer", "tokens", code=self.code(name, f"del {name}\n"))
            self.assertEqual(run.returncode, 1, run.stderr)
            kind, words = value(out, "made/reminders", "case")["failed"]["load"]["~refused"]
            self.assertEqual(kind, "RuntimeError")
            self.assertIn("earlier and after_kept", words)


def workflow():
    if yaml is None:
        raise AssertionError("PyYAML is missing: install the dev requirements (requirements-dev.txt) so this test can run")
    with open(os.path.join(ROOT, ".github", "workflows", "recorder.yml"), encoding="utf-8") as f:
        wf = yaml.safe_load(f)
    wf["on"] = wf.pop(True, wf.get("on"))   # (YAML 1.1 reads a bare `on` as True)
    return wf


class Workflow(unittest.TestCase):
    def test_it_runs_by_hand_and_for_the_recorder_on_rust_only(self):
        on = workflow()["on"]
        self.assertEqual(sorted(on), ["pull_request", "push", "workflow_dispatch"])
        for event in ("push", "pull_request"):
            self.assertEqual(on[event]["branches"], ["rust"])
            self.assertEqual(on[event]["paths"], ["tools/recorder/**", "tools/make_samples.py", "tests/test_recorder*",
                                                  "tests/fixtures/**", ".github/workflows/recorder.yml"])

    def test_it_only_reads(self):
        wf = workflow()
        self.assertEqual(wf["permissions"], {"contents": "read"})
        for name, job in wf["jobs"].items():
            self.assertNotIn("permissions", job, name)
            self.assertLessEqual(job["timeout-minutes"], 90, name)
        self.assertNotIn("secrets.", json.dumps(wf))

    def test_the_image_twice_and_the_checkout_and_every_pair_compared(self):
        job = workflow()["jobs"]["image"]
        self.assertRegex(job["env"]["IMAGE"], r"^ghcr\.io/sanguity/sanguity@sha256:[0-9a-f]{64}$")
        runs = "\n".join(str(st.get("run", "")) for st in job["steps"])
        self.assertNotRegex(runs, r"docker (run|create)")   # only as in_image.sh does
        self.assertEqual(re.findall(r'in_image\.sh "\$IMAGE" "\$RECORDINGS/([\w-]+)"', runs), ["image-1", "image-2"])
        self.assertIn('--out "$RECORDINGS/checkout"', runs)
        self.assertIn("refs/tags/v0.4.0", runs)
        for pair in ("image-1 image-2", "image-1 checkout", "image-2 checkout"):
            self.assertIn(f'"{pair}"', runs)

    def test_no_failure_is_hidden_and_nothing_is_pasted_into_a_command(self):
        for name, job in workflow()["jobs"].items():
            self.assertNotIn("continue-on-error", job, name)   # weakened: the reverse: this keeps it out of the workflow
            for st in job["steps"]:
                self.assertNotIn("continue-on-error", st, st)   # weakened: the reverse: this keeps it out of the workflow
                run = str(st.get("run", ""))
                self.assertNotIn("${{", run)
                for line in run.splitlines():   # (|| failed=1: the step's own exit code, test_a_difference_...)
                    self.assertNotIn("||", line.removesuffix(" || failed=1"), line)

    def compared(self, code="same", differ=()):
        """The compare step's exit code and words, with a stand-in for compare.py and three made-up made.json."""
        run = next(st["run"] for st in workflow()["jobs"]["image"]["steps"] if "compare.py" in str(st.get("run", "")))
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "tools", "recorder"))
            with open(os.path.join(tmp, "tools", "recorder", "compare.py"), "w", encoding="utf-8") as f:
                f.write(f"import os, sys\npair = tuple(map(os.path.basename, sys.argv[1:]))\n"
                        f"print('compared', *pair)\nsys.exit(pair in {list(differ)!r})\n")
            for name in ("image-1", "image-2", "checkout"):
                os.makedirs(os.path.join(tmp, "out", name))
                with open(os.path.join(tmp, "out", name, "made.json"), "w", encoding="utf-8") as f:
                    json.dump({"code": {"digest": "same" if name != "checkout" else code}}, f)
            folder = os.path.join(tmp, "bin")
            os.makedirs(folder)
            os.symlink(sys.executable, os.path.join(folder, "python"))
            done = subprocess.run(["bash", "-e", "-c", run], cwd=tmp, capture_output=True, text=True, timeout=60,
                                  env=dict(os.environ, RECORDINGS=os.path.join(tmp, "out"),
                                           PATH=folder + os.pathsep + os.environ["PATH"]))
            with open(os.path.join(tmp, "out", "compare.txt"), encoding="utf-8") as f:
                self.assertEqual(f.read().count("compared "), 3, done.stdout + done.stderr)   # one that differs stops none
            return done

    def test_a_difference_or_other_code_fails_it(self):
        self.assertEqual(self.compared().returncode, 0)
        for pair in (("image-1", "image-2"), ("image-1", "checkout"), ("image-2", "checkout")):
            self.assertNotEqual(self.compared(differ=[pair]).returncode, 0, pair)
        other = self.compared(code="other")
        self.assertNotEqual(other.returncode, 0)
        self.assertIn("isn't the image's", other.stdout)

    def test_what_it_keeps_and_that_a_failed_recording_is_kept_too(self):
        steps = workflow()["jobs"]["image"]["steps"]
        kept = [st for st in steps if str(st.get("uses", "")).startswith("actions/upload-artifact@")]
        self.assertEqual([st["with"]["path"] for st in kept], ["${{ env.RECORDINGS }}"])
        first = next(i for i, st in enumerate(steps) if "in_image.sh" in str(st.get("run", "")))
        for st in steps[first + 1:]:
            self.assertEqual(st.get("if"), "${{ !cancelled() }}", st.get("name"))

    def test_the_ten_years_twice(self):
        steps = workflow()["jobs"]["cases"]["steps"]
        run = next(st for st in steps if "test_recorder_cases.py" in str(st.get("run", "")))
        self.assertEqual(run["env"]["RECORDER_BIG"], "1")   # (a string: 1 alone would be a number)


if __name__ == "__main__":
    unittest.main()
