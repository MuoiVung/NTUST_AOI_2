"""Entry script (also used by the .exe build). Same as `python -m aoi`."""

from aoi.__main__ import main

if __name__ == "__main__":  # the desktop-window helper process must not start the app again
    main()
