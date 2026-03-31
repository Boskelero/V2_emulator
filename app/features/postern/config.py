from app.features.postern.set_proxy import set_proxy
from app.features.postern import rules


def run_poster_workflow(*, serial=None, adb=None, logger=None, **kwargs) -> bool:
    """Set proxy, then run Postern rules taps. Returns True on success."""
    ok = set_proxy(serial=serial, adb=adb, logger=logger)
    if not ok:
        return False
    try:
        
        print('Setting rules now....')
        rules.run(serial, adb, logger)
        return True
    
    except Exception:
        return False
