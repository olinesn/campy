"""
The rig I/O box's code that lives in campy: what the box's daemon (iobox-d, on the box's Raspberry Pi 5) imports, so
the daemon and campy's own readers share one implementation.

  clockfile  iobox-clock.json: the box's board time on lab time (TAI), its format, writer, reader and fit.

Nothing here imports more of campy than strictjson and syncmatch (the standard library and numpy), nor PyQt or
OpenCV: the box's Pi installs campy with --no-deps and numpy.
"""
