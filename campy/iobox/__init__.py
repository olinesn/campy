"""
The rig I/O box's code that lives in campy: what the box's daemon (iobox-d, on the box's Raspberry Pi 5) imports, so
the daemon and campy's own readers share one implementation.

  daemon     iobox-d itself: the board's UART, served to campy over the network, with the rules that keep the outputs
             safe when a link fails.
  link       campy's end of that connection (port: socket://<box>:7400).
  clockfile  iobox-clock.json: the box's board time on lab time (TAI), its format, writer, reader and fit.

Nothing here imports more of campy than strictjson and syncmatch (the standard library and numpy), nor PyQt or
OpenCV: the box's Pi installs campy with --no-deps, numpy and pyserial.
"""
