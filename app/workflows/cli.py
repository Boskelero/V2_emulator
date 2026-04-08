from __future__ import annotations


class WorkflowMenu:
    def __init__(self, parent_menu):
        self.parent = parent_menu

    def show(self):
        while True:
            print("\n=== Workflow Tools ===")
            print("1) New job")
            print("2) Run cycle")
            print("3) Setup proxy then Telegram")
            print("4) Run full workflow")
            print("q) Back")
            choice = input("Select: ").strip().lower()
            if choice == "1":
                self.new_job()
            elif choice == "2":
                self.run_cycle()
            elif choice == "3":
                self.setup_proxy_and_telegram()
            elif choice == "4":
                self.run_full_workflow()
            elif choice in {"q", "quit", "back"}:
                return
            else:
                print("Invalid selection.")

    # Actions -------------------------------------------------------------
    def new_job(self):
        name = input("Job name (blank for 'unnamed'): ").strip() or "unnamed"
        job = self.parent.job_service.create_job(name)
        print(f"Created job {job.id} ({job.name}) status={job.status}")

    def run_cycle(self):
        result = self.parent.cycle_runner.run_once()
        self.parent._print_cycle_result(result)

    def setup_proxy_and_telegram(self):
        ok = self.parent.install_sockstun()
        if ok is False:
            print("Telegram skipped because proxy setup failed.")
            return
        self.parent.install_telegram()

    def run_full_workflow(self):
        result = self.parent.cycle_runner.run_workflow()
        self.parent._print_cycle_result(result)
