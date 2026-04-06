# App api_id field (tap only placeholder)
    time.sleep(0.5)
    adb.shell("input tap 500 725", device=serial)  # requested coords
    time.sleep(1.0)
    api_id_val, api_id_reason = _extract_api_value(adb, serial, kind="id", logger=logger)
    if not api_id_val:
        if logger:
            logger.warning("api_id_not_found: %s", api_id_reason or "")
        print("ERROR: api_id_not_found")
        return False

    # App api_hash field (tap only placeholder)
    time.sleep(0.3)
    adb.shell("input tap 500 1000", device=serial)  # requested coords
    time.sleep(1.0)
    api_hash_val, api_hash_reason = _extract_api_value(adb, serial, kind="hash", logger=logger)
    if not api_hash_val:
        if logger:
            logger.warning("api_hash_not_found: %s", api_hash_reason or "")
        print("ERROR: api_hash_not_found")
        return False