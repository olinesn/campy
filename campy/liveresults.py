"""
campy.liveresults is luc3d_feeds.liveresults: the same module, under campy's old name. It
moved to LUC3D-LIVE's contract package (luc3d-live-feeds, packages/feeds in
github.com/olinesn/LUC3D-LIVE), which campy, LUC3D-LIVE and every live module
share; campy needs it and nothing else of LUC3D-LIVE.
"""

import sys

import luc3d_feeds.liveresults

sys.modules[__name__] = luc3d_feeds.liveresults
