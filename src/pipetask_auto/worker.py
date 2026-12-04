"""Compatibility entry point for the installed pipetask execution backend."""
from .backends.pipetask_worker import main

if __name__ == "__main__":
    raise SystemExit(main())
