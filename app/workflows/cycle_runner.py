class CycleRunner:
    """Coordinates a single automation cycle."""

    def __init__(self, job_service, device_manager, proxy_manager, logger):
        self.job_service = job_service
        self.device_manager = device_manager
        self.proxy_manager = proxy_manager
        self.logger = logger

    def run_once(self):
        # TODO: implement full cycle orchestration
        self.logger.info("Cycle run requested (not implemented yet)")
        return "not implemented"
