"""Isolated subprocess entrypoint for PB1. No inherited secrets or API calls.

Process separation is not an OS security sandbox. Runtime memory and egress
still need operational review before enabling the transport in Railway.
"""
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
import os
import subprocess
import sys
import tempfile

from research_lab.pb_reference import TZ
from research_lab.pb_handoff import validate_packet,evaluate
from research_lab.pb_transport import (decode,encode,validate_result,MAX_ENVELOPE,MAX_REPLY,WORKER_SECONDS)

def run_worker(packet,python,clock=None):
    clock=clock or (lambda:datetime.now(TZ))
    validate_packet(packet,clock())
    interpreter=Path(python)
    if not interpreter.is_absolute() or not interpreter.is_file() or not os.access(interpreter,os.X_OK):
        raise RuntimeError("PB1 worker unavailable")
    raw=encode(packet,MAX_ENVELOPE)
    root=str(Path(__file__).resolve().parents[1])
    entry="import sys; sys.path.insert(0,sys.argv[1]); from research_lab.pb_worker import main; main()"
    with tempfile.TemporaryDirectory(prefix="pb1-") as work:
        env={"PATH":"/usr/bin:/bin","HOME":work,"TMPDIR":work,"LANG":"C.UTF-8",
             "OMP_NUM_THREADS":"1","OPENBLAS_NUM_THREADS":"1","MKL_NUM_THREADS":"1",
             "NUMEXPR_NUM_THREADS":"1","NUMBA_NUM_THREADS":"1","NUMBA_CACHE_DIR":work,
             "MPLCONFIGDIR":work,"XDG_CACHE_HOME":work}
        proc=subprocess.run([str(interpreter),"-I","-B","-c",entry,root],
            input=raw,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
            cwd=work,env=env,timeout=WORKER_SECONDS,check=False)
        if proc.returncode!=0:raise RuntimeError("PB1 worker failed")
        result=decode(proc.stdout,MAX_REPLY)
    return validate_result(packet,result,clock())

def main():
    # Keep the pilot Linux-only and cap CPU/file writes. Parent caps wall time.
    import resource
    resource.setrlimit(resource.RLIMIT_CPU,(20,20))
    resource.setrlimit(resource.RLIMIT_FSIZE,(16*1024*1024,16*1024*1024))
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    if sys.version_info[:2]!=(3,12):raise RuntimeError("PB1 requires Python 3.12")
    raw=sys.stdin.buffer.read(MAX_ENVELOPE+1)
    packet=decode(raw,MAX_ENVELOPE)
    with redirect_stdout(sys.stderr):
        result=evaluate(packet)
    sys.stdout.buffer.write(encode(result,MAX_REPLY))
    sys.stdout.buffer.flush()

if __name__=="__main__":
    main()
