"""One fixed WebAssembly interpreter per private test. No Django import in this process."""
import json
import os
from pathlib import Path
import sys
import threading
import time

import wasmtime as wasm

ROOT = Path(__file__).resolve().parent
LIMIT = 128 * 1024

# This string is interpreted only by the WASI guest. Keep trace construction
# lightweight so that diagnostic printing does not consume most of a time limit.
GUEST = r"""
import sys
def short_error(kind, value, tb):
    frame = tb
    while frame and frame.tb_next:
        frame = frame.tb_next
    line = getattr(value, 'lineno', None) or (frame.tb_lineno if frame else '?')
    print(f'{kind.__name__} at line {line}: {value}', file=sys.stderr)
sys.excepthook = short_error
src = sys.argv.pop()
sys.argv[0] = 'solution.py'
try:
    program = compile(src, 'solution.py', 'exec')
except SyntaxError as problem:
    print(f'{problem.__class__.__name__} at line {problem.lineno}: {problem.msg}', file=sys.stderr)
    sys.exit(65)
exec(program, {'__name__': '__main__', '__file__': 'solution.py'})
"""


def main():
    job = json.load(sys.stdin.buffer)
    cfg = wasm.Config()
    cfg.cranelift_opt_level = 'none'
    cfg.epoch_interruption = True
    cfg.cache = True
    engine = wasm.Engine(cfg)
    module = wasm.Module.from_file(engine, str(ROOT / 'python.wasm'))
    linker = wasm.Linker(engine)
    linker.define_wasi()
    output, errors = bytearray(), bytearray()

    def writer(target):
        def write(data):
            if len(data) + len(target) > LIMIT:
                os._exit(125)  # hard stop even if the guest ignores a broken pipe
            target.extend(data)
            return len(data)
        return write

    with wasm.Store(engine) as store:
        config = wasm.WasiConfig()
        config.argv = ['/python.wasm', '-P', '-B', '-S', '-X', 'utf8', '-c', GUEST, job['source']]
        config.env = [('PYTHONHOME', '/usr/local')]
        config.stdin_file = job['stdin_path']
        config.stdout_custom = writer(output)
        config.stderr_custom = writer(errors)
        config.preopen_dir(str(ROOT / 'pylib'), '/usr/local/lib', fs_mutable=False)
        store.set_limits(memory_size=job['mb'] * 1024 * 1024)
        store.set_epoch_deadline(1)
        store.set_wasi(config)
        exports = linker.instantiate(store, module).exports(store)
        timer = threading.Timer(job['ms'] / 1000, engine.increment_epoch)
        # WASI sleep and other blocking host calls cannot receive epoch interrupts.
        watchdog = threading.Timer(job['ms'] / 1000 + 0.5, os._exit, args=(124,))
        timer.daemon = watchdog.daemon = True
        timer.start()
        watchdog.start()
        verdict = 'OK'
        start = time.monotonic()
        try:
            exports['_start'](store)
        except wasm.ExitTrap as exc:
            if exc.code:
                verdict = 'RUNTIME_ERROR'
                if exc.code == 65 and errors.startswith((b'SyntaxError', b'IndentationError', b'TabError')):
                    verdict = 'COMPILATION_ERROR'
                elif b'MemoryError at line ' in errors:
                    verdict = 'MEMORY_LIMIT_EXCEEDED'
        except wasm.Trap as exc:
            verdict = 'TIME_LIMIT_EXCEEDED' if exc.trap_code == wasm.TrapCode.INTERRUPT else 'RUNTIME_ERROR'
        finally:
            timer.cancel()
            watchdog.cancel()
        ms = round((time.monotonic() - start) * 1000)
        if ms > job['ms']:
            verdict = 'TIME_LIMIT_EXCEEDED'
        print(json.dumps(dict(verdict=verdict, ms=ms, kb=exports['memory'].data_len(store) // 1024,
                              output=output.decode('utf-8', 'replace'), error=errors.decode('utf-8', 'replace'))), flush=True)
        # This one-shot child owns no persistent resources. Finish before async
        # WASI output callbacks can race Python interpreter finalization.
        os._exit(0)


if __name__ == '__main__':
    main()
