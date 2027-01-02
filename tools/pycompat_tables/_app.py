"""What the tables shape_values and wrong_forms share: a maker that needs the whole server, run as a program"""
import os, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def asked(module):
    """What a maker run as a program prints, in a process of its own: the server reads its settings as it is imported"""
    with tempfile.TemporaryDirectory() as data:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("SANGUITY_", "CONNECTED_"))}
        env.update(SANGUITY_DATA=data, SANGUITY_KEY_FILE=os.path.join(data, "keys", "data_key"),
                   SANGUITY_BACKUPS=os.path.join(data, "backups"), SANGUITY_RECORDS=os.path.join(data, "records"))
        made = subprocess.run([sys.executable, "-P", "-B", os.path.abspath(module)], env=env, cwd=ROOT, check=True,
                              capture_output=True, text=True, encoding="ascii")
    return made.stdout.splitlines()
