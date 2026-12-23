#!/usr/bin/env python3
"""Launch the tkinter Xboard editor straight from a source checkout.

    python3 apps/xboard_tk.py            # pick a device in the window
    python3 apps/xboard_tk.py --sim      # start with a simulated Xboard 61
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'python'))
from xboard.gui_tk import main  # noqa: E402

sys.exit(main())
