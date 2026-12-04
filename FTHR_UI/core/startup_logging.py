"""Initialize console streams without persisting free-form application output."""
import os
import sys


def setup_file_logging(*, startup_policy_result=None):
    # Frozen GUI builds have no console. Libraries that flush stderr still
    # need a stream. Support diagnostics use DiagnosticSession exclusively.
    for name in ('stdout', 'stderr'):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, 'w', encoding='utf-8'))
    if startup_policy_result is not None:
        print(f'[Startup] Extension-point policy: {startup_policy_result.status}')
