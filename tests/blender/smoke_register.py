import sys, os, traceback
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
import bpy
try:
    import colorgd
    colorgd.register()
    print("REGISTER OK")
    print("ops:", len([o for o in dir(bpy.ops.colorgd)]))
    colorgd.unregister()
    print("UNREGISTER OK")
    colorgd.register()
    colorgd.unregister()
    print("REREGISTER OK")
except Exception:
    traceback.print_exc()
