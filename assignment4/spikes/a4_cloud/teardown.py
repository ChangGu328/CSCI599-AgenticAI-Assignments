"""Removes the throwaway resources of the spikes and lists what is left (dry run unless --live). See README.md."""

from cloudspike.teardown import main

if __name__ == "__main__":
    raise SystemExit(main())
