"""The reference recorder inside a published image (tools/recorder/in_image.sh), and the workflow that compares such a
recording with a plain checkout's (.github/workflows/recorder.yml). There is no Docker here: a stand-in on the PATH
notes the command it is given and, for some tests, carries it out with the mounted folders in their own places."""
import gzip, hashlib, io, json, os, re, shutil, stat, subprocess, sys, tarfile, tempfile, unittest

from test_recorder_record import ROOT, Temp, value

try:
    import yaml
except ImportError:   # not a skip: workflow() fails, saying how to fix it
    yaml = None

SCRIPT = os.path.join(ROOT, "tools", "recorder", "in_image.sh")
DIGEST = "sha256:" + "0123456789abcdef" * 4
IMAGE = "ghcr.io/example/app@" + DIGEST
CASE = "upload/ccda/maple-grove-ccd"
PAIRS = (("image-1", "image-2"), ("image-1", "checkout"), ("image-2", "checkout"),
         ("phone-image-1", "phone-image-2"), ("phone-image-1", "phone-checkout"), ("phone-image-2", "phone-checkout"))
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

    def test_the_phone_command(self):
        """--phone, ahead of the recorder's own arguments: phone.py, which writes no start-up folders."""
        run, calls = self.run_script(IMAGE, self.path("out"), "--phone", "--case", "a b*")
        self.assertEqual(run.returncode, 7)
        user = f"{os.getuid()}:{os.getgid()}"
        self.assertEqual(calls, [[
            "run", "--rm", "--network", "none", "--read-only", "--tmpfs", "/tmp", "--user", user,
            "--entrypoint", "python3", "-v", f"{ROOT}:/repo:ro", "-v", f"{os.path.realpath(self.path('out'))}:/out",
            IMAGE, "-I", "-B", "/repo/tools/recorder/phone.py", "--case", "a b*",
            "--code", "/app", "--fixtures", "/repo/tests/fixtures", "--out", "/out"]])
        self.assertFalse(os.path.exists(self.path("out.inputs")))

    def test_the_http_commands(self):
        """--http and --shapes: over_http.py and shapes.py, which write no start-up folders."""
        for flag, script, out in (("--http", "over_http.py", "/out"), ("--shapes", "shapes.py", "/out/shapes.tsv")):
            run, calls = self.run_script(IMAGE, self.path(flag), flag)
            self.assertEqual(run.returncode, 7, run.stderr)   # the fake docker's own
            after = calls[-1][calls[-1].index(IMAGE) + 1:]
            self.assertEqual(after[:3], ["-I", "-B", "/repo/tools/recorder/" + script])
            self.assertEqual(after[-2:], ["--out", out])
            self.assertFalse(os.path.exists(self.path(flag + ".inputs")))

    def test_the_pages_are_read_in_fresh_processes(self):
        run, calls = self.run_script(IMAGE, self.path("out"), "--pages")
        self.assertEqual(run.returncode, 7, run.stderr)   # the fake docker's own
        after = calls[0][calls[0].index(IMAGE) + 1:]
        self.assertEqual(after[:3], ["-I", "-B", "/repo/tools/recorder/pages.py"])
        self.assertEqual(after[3], "--fresh")

    def test_it_says_what_it_records_and_as_whom(self):
        """What a failed run in CI is read from."""
        run, _ = self.run_script(IMAGE, self.path("out"))
        for words in (IMAGE, "record.py", f"{os.getuid()}:{os.getgid()}", os.path.realpath(self.path("out"))):
            self.assertIn(words, run.stderr)

    def test_the_phone_command_records(self):
        out = self.path("out")
        run, _ = self.run_script(IMAGE, out, "--phone", "--case", "phone/limits", "--any-versions", carry_out=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertTrue(value(out, "phone/limits", "requests"))
        self.assertTrue(value(out, ".", "made")["done"])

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


class Inputs(Temp):
    """tools/recorder/inputs.py: why a start-up case's before.input.sha256 differs between two recordings."""

    def recording(self, name, members, sha):
        out = self.path(name)
        os.makedirs(os.path.join(out, "startup", "made-up"))
        with open(os.path.join(out, "startup", "made-up", "startup.json"), "w", encoding="ascii") as f:
            json.dump({"before": {"input": {"sha256": sha}}}, f)
        os.makedirs(out + ".inputs")
        with tarfile.open(os.path.join(out + ".inputs", "made-up.tar.gz"), "w:gz") as tar:
            for member, (body, mode) in members.items():
                info = tarfile.TarInfo(member)
                info.size, info.mode = len(body), mode
                tar.addfile(info, io.BytesIO(body))
        return out

    def said(self, a, b):
        run = subprocess.run([sys.executable, "-I", "-B", os.path.join(ROOT, "tools", "recorder", "inputs.py"), a, b],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        return run.stdout

    def test_the_members_that_differ_are_named_with_size_and_digest(self):
        same = {"keys/data_key": (b"made-up key", 0o600)}
        a = self.recording("a", {**same, "sanguity.db": (b"one", 0o600), "gone": (b"g", 0o600)}, "1")
        b = self.recording("b", {**same, "sanguity.db": (b"three", 0o600), "new": (b"n", 0o600)}, "2")
        said = self.said(a, b)
        for name, body in (("sanguity.db", b"one"), ("sanguity.db", b"three"), ("gone", b"g"), ("new", b"n")):
            self.assertRegex(said, rf"{name}.* {len(body)} bytes, mode 600, sha256 {hashlib.sha256(body).hexdigest()}")
        self.assertNotIn("data_key", said)
        self.assertIn("made-up", said.splitlines()[0])

    def test_nothing_is_said_where_the_digests_agree(self):
        members = {"sanguity.db": (b"one", 0o600)}
        self.assertEqual(self.said(self.recording("a", members, "1"), self.recording("b", {}, "1")), "")

    def test_the_same_members_and_a_missing_archive_are_said(self):
        members = {"sanguity.db": (b"one", 0o600)}
        a, b = self.recording("a", members, "1"), self.recording("b", members, "2")
        self.assertIn("same members", self.said(a, b))
        os.remove(os.path.join(b + ".inputs", "made-up.tar.gz"))
        self.assertIn("FileNotFoundError", self.said(a, b))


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
                                                  "tests/fixtures/**", ".github/workflows/recorder.yml", "server/**",
                                                  "demo/**", "watch/**", "requirements.txt",
                                                  "www/js/growth-lms.json", "lab-aliases.json", "lab-test-pages.json",
                                                  "condition-presets.json", "explanations.json", "corrections.json",
                                                  "crates/store/tests/data/**",
                                                  *(["crates/records/**"] if event == "push" else [])])

    def test_it_only_reads(self):
        wf = workflow()
        self.assertEqual(wf["permissions"], {"contents": "read"})
        for name, job in wf["jobs"].items():
            self.assertNotIn("permissions", job, name)
            self.assertLessEqual(job["timeout-minutes"], 90, name)
        self.assertNotIn("secrets.", json.dumps(wf))

    def test_the_image_twice_and_the_checkout_and_every_pair_compared(self):
        job = workflow()["jobs"]["image"]
        self.assertEqual(job["env"]["IMAGE"], "ghcr.io/sanguity/sanguity@sha256:"
                         "8a9fe1b2a85d155a87827b2afdda2cbe8c14f0f0ae008f0225bb39eaa742bf06")
        runs = "\n".join(str(st.get("run", "")) for st in job["steps"])
        self.assertNotRegex(runs, r"docker (run|create)")   # only as in_image.sh does
        self.assertEqual(re.findall(r'(?m)in_image\.sh "\$IMAGE" "\$RECORDINGS/([\w-]+)"$', runs), ["image-1", "image-2"])
        self.assertEqual(re.findall(r'in_image\.sh "\$IMAGE" "\$RECORDINGS/([\w-]+)" --phone', runs),
                         ["phone-image-1", "phone-image-2"])
        self.assertIn('--out "$RECORDINGS/checkout"', runs)
        self.assertRegex(runs, r'tools/recorder/phone\.py [^\n]*--out "\$RECORDINGS/phone-checkout"')
        self.assertIn("refs/tags/v0.4.2", runs)
        self.assertNotIn("0.4.0", json.dumps(job))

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
        """The compare step's exit code and words, with a stand-in for compare.py and six made-up made.json."""
        run = next(st["run"] for st in workflow()["jobs"]["image"]["steps"] if "compare.py" in str(st.get("run", "")))
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "tools", "recorder"))
            with open(os.path.join(tmp, "tools", "recorder", "compare.py"), "w", encoding="utf-8") as f:
                f.write("import os, sys\nfolders = [os.path.basename(a) for a in sys.argv[1:] if a[0] != '-']\n"
                        "print('compared', *folders, *(a for a in sys.argv[1:] if a[0] == '-'))\n"
                        f"sys.exit(tuple(folders) in {list(differ)!r})\n")
            with open(os.path.join(tmp, "tools", "recorder", "inputs.py"), "w", encoding="utf-8") as f:
                f.write("import os, sys\nprint('inputs', *map(os.path.basename, sys.argv[1:]))\n")
            for name in [n for pair in PAIRS for n in pair]:
                os.makedirs(os.path.join(tmp, "out", name), exist_ok=True)
                with open(os.path.join(tmp, "out", name, "made.json"), "w", encoding="utf-8") as f:
                    json.dump({"code": {"digest": "same" if not name.endswith("checkout") else code},
                               "python": "3.12", "sqlite": "3"}, f)
            folder = os.path.join(tmp, "bin")
            os.makedirs(folder)
            os.symlink(sys.executable, os.path.join(folder, "python"))
            done = subprocess.run(["bash", "-e", "-c", run], cwd=tmp, capture_output=True, text=True, timeout=60,
                                  env=dict(os.environ, RECORDINGS=os.path.join(tmp, "out"),
                                           PATH=folder + os.pathsep + os.environ["PATH"]))
            with open(os.path.join(tmp, "out", "compare.txt"), encoding="utf-8") as f:
                lines = f.read().splitlines()
            said = [line.split()[1:] for line in lines if line.startswith("compared ")]
            inputs = [tuple(line.split()[1:]) for line in lines if line.startswith("inputs ")]
            self.assertEqual(inputs, list(PAIRS[:3]))   # the recordings that have start-up folders
            self.assertEqual([tuple(x[:2]) for x in said], list(PAIRS), done.stdout + done.stderr)   # one stops none
            # between the image's and the checkout's: a growth percentile's last digits, the phone answers' label, no more
            given = lambda flag: [tuple(x[:2]) for x in said if x[2:] == [flag]]   # noqa: E731
            self.assertEqual(given("--excuse-label"), [p for p in PAIRS if p[1] == "phone-checkout"])
            self.assertEqual(given("--excuse-growth"), [p for p in PAIRS if p[1] == "checkout"])
            self.assertEqual({tuple(x[2:]) for x in said}, {(), ("--excuse-label",), ("--excuse-growth",)})
            return done

    def test_a_difference_or_other_code_fails_it(self):
        self.assertEqual(self.compared().returncode, 0)
        for pair in PAIRS:
            self.assertNotEqual(self.compared(differ=[pair]).returncode, 0, pair)
        other = self.compared(code="other")
        self.assertNotEqual(other.returncode, 0)
        self.assertIn("isn't the image's", other.stdout)

    def test_the_large_cases_are_recorded_whole_and_compared_outside_what_is_kept(self):
        job = workflow()["jobs"]["whole"]
        steps = job["steps"]
        names = [st.get("name") for st in steps]
        at = names.index("The large cases, recorded whole")
        self.assertGreater(at, names.index("The server of v0.4.2, and the packages it pins"))
        record, toolchain, compare = steps[at:]
        for st in (toolchain, compare):
            self.assertEqual(st["if"], "${{ !cancelled() }}", st)
        self.assertNotIn("RECORDINGS", json.dumps(job))   # neither committed nor uploaded
        self.assertNotIn("upload-artifact", json.dumps(job))
        self.assertIn('cp -r tests/fixtures/recorded "$RUNNER_TEMP/whole"', record["run"])
        layers = ("rows", "steps", "charts", "raw", "assembled", "page", "search", "reminders", "body", "export")
        self.assertIn(f"for layer in {' '.join(layers)}; do", record["run"])
        self.assertIn('--code "$RUNNER_TEMP/code" --fixtures tests/fixtures --case \'[bdt]*\'', record["run"])
        self.assertIn('--layer "$layer" --whole', record["run"])
        self.assertIn("for case in big demo demo@America/New_York demo@Pacific/Auckland together; do", record["run"])
        # the five are the cases held as hashes in the layers recorded
        recorded = os.path.join(ROOT, "tests", "fixtures", "recorded", "server")
        hashed = set()
        for folder, _, files in os.walk(recorded):
            for name in {layer + ".json" for layer in layers} & set(files):
                with open(os.path.join(folder, name), encoding="ascii") as f:
                    if "summarised" in (json.load(f) or ()):
                        hashed.add(os.path.relpath(folder, recorded))
        self.assertTrue(hashed)
        self.assertLessEqual(hashed, {"big", "demo", "demo@America/New_York", "demo@Pacific/Auckland", "together"})
        matching = ("together", "made/choices")
        self.assertIn(f"for case in {' '.join(matching)}; do", record["run"])
        self.assertIn('--case "$case" --layer matching --whole', record["run"])
        self.assertIn("--case made/choices --layer choices --whole", record["run"])
        self.assertIn('choices.json" "$RUNNER_TEMP/whole/server/made/choices/choices.json"', record["run"])
        whole = {("matching", case) for case in matching} | {("choices", "made/choices")}
        # a layer held as hashes that the tests run here read case by case is recorded whole too, each case of it. The
        # whole file of such a test is looked through: it may read them in a function of its own
        tests = os.path.join(ROOT, "crates", "records", "tests")
        read = set()
        for name in sorted(os.listdir(tests)):
            if name.endswith(".rs"):
                with open(os.path.join(tests, name), encoding="utf-8") as f:
                    text = f.read()
                if re.search(r"^fn \w*as_recorded\(", text, re.M):
                    read |= set(re.findall(r'\bcases\("(\w+)"\)', text))
        self.assertLessEqual({"body", "matching"}, read)
        for layer in sorted(read - set(layers)):
            for folder, _, files in os.walk(os.path.dirname(recorded)):
                if layer + ".json" in files:
                    with open(os.path.join(folder, layer + ".json"), encoding="ascii") as f:
                        held = "summarised" in (json.load(f) or ())
                    case = os.path.relpath(folder, recorded)
                    self.assertTrue(not held or (layer, case) in whole,
                                    f"{layer} of {case}: add it to recorder.yml")
        self.assertEqual((toolchain["run"], toolchain["working-directory"]),
                         ("rustup toolchain install --profile minimal --no-self-update", "crates"))
        self.assertEqual((compare["run"], compare["working-directory"]),
                         ('SANGUITY_RECORDED="$RUNNER_TEMP/whole" cargo test --locked -p records --no-fail-fast -- as_recorded',
                          "crates"))

    def test_what_it_keeps_and_that_a_failed_recording_is_kept_too(self):
        names = set()
        for job in ("image", "acts"):
            steps = workflow()["jobs"][job]["steps"]
            kept = [st for st in steps if str(st.get("uses", "")).startswith("actions/upload-artifact@")]
            self.assertEqual([st["with"]["path"] for st in kept], ["${{ env.RECORDINGS }}"])
            names |= {st["with"]["name"] for st in kept}
            first = next(i for i, st in enumerate(steps) if "in_image.sh" in str(st.get("run", "")))
            for st in steps[first + 1:]:
                self.assertEqual(st.get("if"), "${{ !cancelled() }}", st.get("name"))
        self.assertEqual(len(names), 2)   # one run can't keep two things of one name

    def test_what_each_action_writes_and_what_is_answered_over_http_are_compared(self):
        jobs = workflow()["jobs"]
        self.assertEqual({job["env"]["IMAGE"] for job in jobs.values() if "IMAGE" in job.get("env", ())},
                         {jobs["image"]["env"]["IMAGE"]})
        runs = "\n".join(str(st.get("run", "")) for st in jobs["acts"]["steps"])
        for words in ("for file in tools/recorder/cases/acts_*.py; do", '--acts --area "$area" || failed=1',
                      'compare.py "tests/fixtures/recorded/acts/$area" "$RECORDINGS/acts-$area" || failed=1',
                      '"$RECORDINGS/http" --http || failed=1',
                      'compare.py tests/fixtures/recorded/http/scenes "$RECORDINGS/http" || failed=1',
                      '"$RECORDINGS/shapes" --shapes || failed=1',
                      'diff tests/fixtures/recorded/http/shapes.tsv "$RECORDINGS/shapes/shapes.tsv" || failed=1'):
            self.assertIn(words, runs)
        self.assertEqual(runs.count('exit "$failed"'), 2)

    def test_the_ten_years_twice(self):
        steps = workflow()["jobs"]["cases"]["steps"]
        run = next(st for st in steps if "test_recorder_cases.py" in str(st.get("run", "")))
        self.assertEqual(run["env"]["RECORDER_BIG"], "1")   # (a string: 1 alone would be a number)


if __name__ == "__main__":
    unittest.main()
