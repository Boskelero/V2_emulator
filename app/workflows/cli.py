from __future__ import annotations


class WorkflowMenu:
    def __init__(self, parent_menu):
        self.parent = parent_menu

    def show(self):
        while True:
            active = self.parent.job_service.get_current_job()
            if active:
                short = active.id.split("-")[0]
                print(f"\n[Active job] {short} | {active.name} | target={active.target_count} | "
                      f"session={active.session_type} | completed={active.completed_count} | "
                      f"partial={active.partial_count} | failed={active.failed_count} | status={active.status}")
            print("\n=== Job Tools ===")
            print("1) New job")
            print("2) List jobs")
            print("3) Select active job")
            print("4) Show active job status")
            print("5) Run active job")
            print("6) Pause active job")
            print("7) Run single cycle")
            print("8) Setup proxy then Telegram")
            print("9) Run full workflow once")
            print("10) Rescue tools")
            print("11) Process deferred MyTelegram accounts (Phase 2, visible)")
            print("12) Process deferred MyTelegram accounts (Phase 2, headless)")
            print("13) Process deferred Session accounts (Phase 3)")
            print("14) Process deferred accounts (Phase 2 -> Phase 3)")
            print("15) Cleanup stale running jobs (manual interrupt recovery)")
            print("q) Back")
            choice = input("Select: ").strip().lower()
            if choice == "1":
                self.new_job()
            elif choice == "2":
                self.list_jobs()
            elif choice == "3":
                self.select_active_job()
            elif choice == "4":
                self.show_active_job()
            elif choice == "5":
                self.run_active_job()
            elif choice == "6":
                self.pause_active_job()
            elif choice == "7":
                self.run_cycle()
            elif choice == "8":
                self.setup_proxy_and_telegram()
            elif choice == "9":
                self.run_full_workflow()
            elif choice == "10":
                self.rescue_tools()
            elif choice == "11":
                self.run_phase2_mytg_deferred(mode="visible")
            elif choice == "12":
                self.run_phase2_mytg_deferred(mode="headless")
            elif choice == "13":
                self.run_phase3_session_deferred()
            elif choice == "14":
                self.run_deferred_phase2_phase3_pipeline()
            elif choice == "15":
                self.cleanup_stale_running_jobs()
            elif choice in {"q", "quit", "back"}:
                return
            else:
                print("Invalid selection.")

    # Actions -------------------------------------------------------------
    def new_job(self):
        name = input("Job name (blank for 'unnamed'): ").strip() or "unnamed"
        target_raw = input("Target count [1]: ").strip() or "1"
        try:
            target = max(1, int(target_raw))
        except ValueError:
            target = 1
        session_type = input("Session type [both/pyrogram/telethon/tdata] (default both): ").strip().lower() or "both"
        if session_type not in {"both", "pyrogram", "telethon", "tdata"}:
            print("Unsupported session type; defaulting to both.")
            session_type = "both"
        job = self.parent.job_service.create_job(name, target_count=target, session_type=session_type)
        print(f"Created job {job.id} ({job.name}) status={job.status}")

    def list_jobs(self):
        jobs = self.parent.job_service.list_jobs()
        if not jobs:
            print("No jobs.")
            return
        active = self.parent.job_service.get_current_job()
        active_id = active.id if active else None
        print("Jobs:")
        for idx, job in enumerate(jobs, start=1):
            short = job.id.split("-")[0]
            print(
                f"{idx}) {short} | {job.name} | target={job.target_count} | "
                f"session={job.session_type} | completed={job.completed_count} | "
                f"partial={job.partial_count} | failed={job.failed_count} | "
                f"status={job.status} | stop={job.stop_reason or '-'}"
                + (" <-- active" if active_id and job.id == active_id else "")
            )

    def select_active_job(self):
        jobs = self.parent.job_service.list_jobs()
        if not jobs:
            print("No jobs to select.")
            return
        self.list_jobs()
        choice = input("Select job number to activate: ").strip()
        try:
            idx = int(choice) - 1
            if idx < 0 or idx >= len(jobs):
                raise ValueError
        except Exception:
            print("Invalid selection.")
            return
        job = jobs[idx]
        if self.parent.job_service.set_current_job(job.id):
            print(f"Active job set: {job.id} ({job.name})")
        else:
            print("Failed to set active job.")

    def show_active_job(self):
        self.parent.job_runner.show_active_job()

    def run_active_job(self):
        self.parent.job_runner.run_active_job()

    def pause_active_job(self):
        self.parent.job_runner.pause_active_job()

    def rescue_tools(self):
        from app.workflows.rescue_cli import RescueMenu
        RescueMenu(self.parent).show()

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

    def run_phase2_mytg_deferred(self, *, mode: str = "visible"):
        from app.workflows.mytelegram_phase2_runner import run_phase2_mytg_deferred_accounts

        summary = run_phase2_mytg_deferred_accounts(self.parent, mode=mode)
        print(
            "Phase 2 MyTelegram "
            f"(mode={mode}): "
            f"selected={summary.selected} attempted={summary.attempted} "
            f"succeeded={summary.succeeded} skipped_cooldown={summary.skipped_cooldown} "
            f"preserved_partial={summary.preserved_partial}"
        )

    def run_phase3_session_deferred(self):
        from app.workflows.session_phase3_runner import run_phase3_session_deferred_accounts

        summary = run_phase3_session_deferred_accounts(self.parent)
        print(
            "Phase 3 Session: "
            f"selected={summary.selected} attempted={summary.attempted} "
            f"succeeded={summary.succeeded} preserved_partial={summary.preserved_partial}"
        )

    def run_deferred_phase2_phase3_pipeline(self):
        from app.workflows.deferred_pipeline_runner import run_deferred_phase2_phase3_pipeline

        summary = run_deferred_phase2_phase3_pipeline(self.parent, mode="visible")
        print(
            "Deferred pipeline (Phase 2 -> Phase 3): "
            f"selected={summary.selected} phase2_attempted={summary.phase2_attempted} "
            f"phase2_succeeded={summary.phase2_succeeded} phase3_attempted={summary.phase3_attempted} "
            f"phase3_succeeded={summary.phase3_succeeded} complete={summary.completed} "
            f"skipped_complete={summary.skipped_complete}"
        )

    def cleanup_stale_running_jobs(self):
        summary = self.parent.job_service.cleanup_stale_running_jobs(runner_active=False)
        detected = int(summary.get("detected") or 0)
        cleaned = int(summary.get("cleaned") or 0)
        if detected <= 0:
            print("No stale running jobs detected.")
            return
        if cleaned <= 0:
            print("Stale running jobs were detected but none were updated.")
            return
        job_ids = [str(item).strip() for item in (summary.get("job_ids") or []) if str(item).strip()]
        if job_ids:
            print(f"Stale running jobs cleaned: {cleaned}")
            for job_id in job_ids:
                print(f"- {job_id} -> status=stopped stop_reason=manual_interrupt")
            return
        print(f"Stale running jobs cleaned: {cleaned}")
