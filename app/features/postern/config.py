from app.features.postern.set_proxy import set_proxy
from app.features.postern import rules
from app.features.postern.activation import activate_postern


def run_poster_workflow(*, serial=None, adb=None, logger=None, **kwargs) -> bool:
    """Full Postern apply: set proxy, adjust rule, enable VPN, verify."""
    if not serial or adb is None:
        raise ValueError("serial and adb are required for Postern workflow")

    if logger:
        logger.info("[postern] starting workflow for %s", serial)
    ok = set_proxy(serial=serial, adb=adb, logger=logger)
    if not ok:
        return False

    print("Setting rules now....")
    rules.run(serial, adb, logger)

    print("Activating Postern VPN...")
    if not activate_postern(serial=serial, adb=adb, logger=logger):
        print("ERROR: Postern VPN activation failed.")
        return False

    print("Postern activated and verified.")
    return True
