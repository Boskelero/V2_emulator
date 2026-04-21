from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from gui.services.setup_actions_service import SetupActionsService
from gui.services.job_control_service import JobControlService
from gui.services.job_logs_service import JobLogsService
from gui.services.preflight_service import PreflightService
from gui.services.setup_readiness_service import SetupReadinessService
from gui.state.view_models import GUIDataProvider, TableColumnVM
from gui.theme import APP_COLORS, FONT_FAMILY
from gui.utils.ui_actions import copy_to_clipboard
from gui.widgets.action_bar import ActionBar
from gui.widgets.table_panel import TablePanel


class JobsView(tk.Frame):
    def __init__(self, parent: tk.Widget, data_provider: GUIDataProvider):
        super().__init__(parent, bg=APP_COLORS["bg"])
        self.data_provider = data_provider
        self.job_control = JobControlService()
        self.preflight_service = PreflightService(job_control=self.job_control)
        self.setup_readiness = SetupReadinessService()
        self.setup_actions = SetupActionsService()
        self.job_logs = JobLogsService()

        self.selected_job_id: str | None = None
        self._auto_refresh_id: str | None = None
        self._deferred_finish_watch_id: str | None = None
        self._rows_by_job_id: dict[str, dict[str, str]] = {}

        ActionBar(
            self,
            title="Jobs",
            note="Create and run one real job at a time. GUI wraps existing job/workflow services.",
            actions=["Refresh", "Create Job", "Set Active", "Run Job", "Run Deferred Pipeline", "Delete Job", "Copy Job ID"],
            action_map={
                "Refresh": self.refresh,
                "Create Job": self._create_job,
                "Set Active": self._set_active_job,
                "Run Job": self._run_job,
                "Run Deferred Pipeline": self._run_deferred_pipeline,
                "Delete Job": self._delete_job,
                "Copy Job ID": self._copy_selected_job_id,
            },
            primary_actions={"Create Job", "Run Job"},
            enabled=True,
        ).pack(fill="x", pady=(0, 10))

        self.current_panel = tk.Frame(
            self,
            bg=APP_COLORS["panel"],
            highlightthickness=1,
            highlightbackground=APP_COLORS["border"],
            padx=10,
            pady=8,
        )
        self.current_panel.pack(fill="x", pady=(0, 10))
        self.current_job_text = tk.Label(
            self.current_panel,
            text="Active job: -",
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["text"],
            font=(FONT_FAMILY, 10, "bold"),
            anchor="w",
            justify="left",
        )
        self.current_job_text.pack(fill="x")
        self.current_status_text = tk.Label(
            self.current_panel,
            text="Runner: idle",
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["muted"],
            font=(FONT_FAMILY, 9),
            anchor="w",
        )
        self.current_status_text.pack(fill="x", pady=(2, 0))
        self.metrics_help_text = tk.Label(
            self.current_panel,
            text=(
                "Metrics: Completed = successful targets | "
                "Parked = partial records available for later continuation | "
                "Failed = failed targets | "
                "Failed Attempts = unsuccessful tries during processing"
            ),
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["muted"],
            font=(FONT_FAMILY, 8),
            anchor="w",
            justify="left",
            wraplength=980,
        )
        self.metrics_help_text.pack(fill="x", pady=(3, 0))
        self.setup_blocker_text = tk.Label(
            self.current_panel,
            text="Setup: checking...",
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["muted"],
            font=(FONT_FAMILY, 9),
            anchor="w",
            justify="left",
            wraplength=980,
        )
        self.setup_blocker_text.pack(fill="x", pady=(3, 0))
        setup_actions_row = tk.Frame(self.current_panel, bg=APP_COLORS["panel"])
        setup_actions_row.pack(fill="x", pady=(6, 0))
        self.create_template_btn = ttk.Button(
            setup_actions_row,
            text="Create Template",
            style="Secondary.TButton",
            command=self._create_template_from_jobs,
        )
        self.create_template_btn.pack(side="left")

        columns = [
            TableColumnVM("job_id", "Job", 220),
            TableColumnVM("name", "Name", 180),
            TableColumnVM("target", "Target", 70, "center"),
            TableColumnVM("max_attempts", "Max Attempts", 95, "center"),
            TableColumnVM("session_mode", "Session", 90, "center"),
            TableColumnVM("completed", "Completed", 85, "center"),
            TableColumnVM("partial", "Parked", 80, "center"),
            TableColumnVM("failed", "Failed", 80, "center"),
            TableColumnVM("attempts", "Attempts", 80, "center"),
            TableColumnVM("retries", "Failed Attempts", 125, "center"),
            TableColumnVM("phase", "Phase", 130, "center"),
            TableColumnVM("status", "Status", 140, "center"),
            TableColumnVM("stop_reason", "Stop Reason", 140),
            TableColumnVM("updated_at", "Updated", 170),
        ]
        self.table = TablePanel(self, "Job Queue and History", columns=columns, height=7)
        self.table.pack(fill="x", expand=False, pady=(0, 8))
        self.table.tree.bind("<<TreeviewSelect>>", lambda _event: self._on_selected_job_changed())

        self.log_panel = tk.Frame(
            self,
            bg=APP_COLORS["panel"],
            highlightthickness=1,
            highlightbackground=APP_COLORS["border"],
            padx=10,
            pady=10,
        )
        self.log_panel.pack(fill="both", expand=True, pady=(0, 0))

        log_top = tk.Frame(self.log_panel, bg=APP_COLORS["panel"])
        log_top.pack(fill="x")
        tk.Label(
            log_top,
            text="Job Log",
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["text"],
            font=(FONT_FAMILY, 10, "bold"),
            anchor="w",
        ).pack(side="left")
        self.log_source_text = tk.Label(
            log_top,
            text="source: -",
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["muted"],
            font=(FONT_FAMILY, 9),
            anchor="e",
        )
        self.log_source_text.pack(side="right")

        self.log_text = tk.Text(
            self.log_panel,
            height=14,
            bg=APP_COLORS["panel_alt"],
            fg=APP_COLORS["text"],
            insertbackground=APP_COLORS["text"],
            wrap="none",
            relief="flat",
        )
        self.log_text.pack(fill="both", expand=True, pady=(8, 0))
        self.log_text.configure(state="disabled")

        self.bind("<Destroy>", self._on_destroy)

        self.refresh()
        self._schedule_auto_refresh()

    def refresh(self) -> None:
        jobs = self.data_provider.get_jobs()
        rows: list[dict[str, str]] = []
        current_id: str | None = None
        for job in jobs:
            raw_job_id = str(job.job_id or "").replace(" *", "").strip()
            if job.is_current:
                current_id = raw_job_id
            status_display = str(job.status or "-")
            stop_reason_display = self._friendly_stop_reason(job.raw_stop_reason or job.stop_reason)
            rows.append(
                {
                    "job_id": job.job_id,
                    "raw_job_id": raw_job_id,
                    "name": job.name,
                    "target": str(job.target),
                    "max_attempts": str(job.max_attempts),
                    "session_mode": job.session_mode,
                    "completed": str(job.completed),
                    "partial": str(job.partial),
                    "failed": str(job.failed),
                    "attempts": str(job.attempts),
                    "retries": str(job.retries),
                    "phase": str(job.phase or "-"),
                    "status": status_display,
                    "stop_reason": stop_reason_display,
                    "raw_status": job.raw_status or job.status,
                    "raw_stop_reason": job.raw_stop_reason or job.stop_reason,
                    "updated_at": job.updated_at,
                }
            )
        self._rows_by_job_id = {str(row.get("raw_job_id") or ""): row for row in rows}
        self.table.set_rows(rows)

        if not self.selected_job_id and current_id:
            self.selected_job_id = current_id

        if self.selected_job_id:
            selected = self.table.select_by(key="raw_job_id", value=self.selected_job_id)
            if not selected and current_id:
                self.selected_job_id = current_id
                self.table.select_by(key="raw_job_id", value=current_id)

        self._refresh_current_details()
        self._refresh_setup_status()
        self._refresh_log_view()

    def _refresh_current_details(self) -> None:
        active = self.job_control.active_job()
        if not active:
            self.current_job_text.configure(text="Active Job: -")
        else:
            active_id = str(active.id)
            active_row = self._rows_by_job_id.get(active_id, {})
            attempts = str(active_row.get("attempts") or "0")
            failed_attempts = str(active_row.get("retries") or "0")
            parked = str(active_row.get("partial") or active.partial_count)
            display_status = str(active_row.get("status") or self._friendly_status(active.status, active.stop_reason))
            self.current_job_text.configure(
                text="\n".join(
                    [
                        f"Active Job: {active.name}",
                        f"Target: {active.target_count}",
                        f"Max Attempts: {int(getattr(active, 'max_attempts', 6) or 6)}",
                        f"Completed: {active.completed_count}",
                        f"Parked: {parked}",
                        f"Failed: {active.failed_count}",
                        f"Attempts: {attempts}",
                        f"Failed Attempts: {failed_attempts}",
                        f"Status: {display_status}",
                    ]
                )
            )

        if self.job_control.is_running():
            status_text = "Runner: Running"
        else:
            status_text = "Runner: Idle"
        last_error = self.job_control.last_run_error()
        if last_error:
            status_text = f"{status_text} | Last error: {last_error}"
        self.current_status_text.configure(text=status_text)

    def _refresh_setup_status(self) -> None:
        report = self.setup_readiness.run()
        if report.ready:
            self.create_template_btn.configure(state="disabled")
            self.setup_blocker_text.configure(
                text="Setup: Ready",
                fg=APP_COLORS["success"],
            )
            return
        first = report.blockers[0] if report.blockers else "Setup is not ready."
        remaining = max(0, len(report.blockers) - 1)
        suffix = f" (+{remaining} more blockers)" if remaining else ""
        self.create_template_btn.configure(state="normal")
        self.setup_blocker_text.configure(
            text=f"Setup Required: {first}{suffix}",
            fg=APP_COLORS["warning"],
        )

    def _create_template_from_jobs(self) -> None:
        result = self.setup_actions.ensure_template()
        if result.ok:
            messagebox.showinfo("Template Setup", result.message)
        else:
            messagebox.showerror("Template Setup", result.message)
        self.refresh()

    def _refresh_log_view(self) -> None:
        target_job_id = self.selected_job_id
        if not target_job_id:
            active = self.job_control.active_job()
            target_job_id = str(active.id) if active else ""

        snapshot = self.job_logs.read_for_job(target_job_id or "", limit=500)
        self.log_source_text.configure(text=f"source: {snapshot.source} | {snapshot.path}")
        body = "\n".join(snapshot.lines) if snapshot.lines else "(no log lines yet)"
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.insert("1.0", body)
        self.log_text.configure(state="disabled")
        self.log_text.see("end")

    def _on_selected_job_changed(self) -> None:
        row = self.table.get_selected_row()
        if not row:
            return
        self.selected_job_id = str(row.get("raw_job_id") or "").strip() or None
        self._refresh_log_view()

    def _create_job(self) -> None:
        dialog = _CreateJobDialog(self)
        self.wait_window(dialog)
        if not dialog.result:
            return
        payload = dialog.result
        result = self.job_control.create_job(
            name=str(payload.get("name") or ""),
            target_count=int(payload.get("target_count") or 1),
            session_type=str(payload.get("session_type") or "both"),
            max_attempts=int(payload.get("max_attempts") or 6),
        )
        if not result.ok:
            messagebox.showerror("Create Job", result.message)
            return
        self.selected_job_id = str((result.payload or {}).get("job_id") or "")
        self.refresh()
        messagebox.showinfo("Create Job", result.message)

    def _set_active_job(self) -> None:
        row = self.table.get_selected_row()
        if not row:
            messagebox.showwarning("Jobs", "Select a job first.")
            return
        job_id = str(row.get("raw_job_id") or "").strip()
        result = self.job_control.set_active_job(job_id)
        if not result.ok:
            messagebox.showerror("Jobs", result.message)
            return
        self.selected_job_id = job_id
        self.refresh()

    def _run_job(self) -> None:
        selected_job_id = self._selected_or_active_job_id()
        report = self.preflight_service.run(job_id=selected_job_id)
        if report.blockers:
            self._show_preflight_report(report, title="Preflight Blocked")
            return

        if report.warnings:
            continue_anyway = messagebox.askyesno(
                "Preflight Warnings",
                "Preflight returned warnings. Continue running job?",
            )
            if not continue_anyway:
                return

        result = self.job_control.run_job(job_id=selected_job_id)
        if not result.ok:
            messagebox.showerror("Run Job", result.message)
            return
        self.refresh()
        messagebox.showinfo("Run Job", result.message)

    def _run_deferred_pipeline(self) -> None:
        selected_job_id = self._selected_or_active_job_id()
        result = self.job_control.run_deferred_pipeline(job_id=selected_job_id, mode="visible")
        if not result.ok:
            messagebox.showerror("Run Deferred Pipeline", result.message)
            return
        self.refresh()
        messagebox.showinfo("Run Deferred Pipeline", result.message)
        self._schedule_deferred_finish_watch()

    def _pause_job(self) -> None:
        result = self.job_control.pause_active_job()
        if not result.ok:
            messagebox.showerror("Pause Job", result.message)
            return
        self.refresh()
        messagebox.showinfo("Pause Job", result.message)

    def _delete_job(self) -> None:
        row = self.table.get_selected_row()
        if not row:
            messagebox.showwarning("Delete Job", "Select a job first.")
            return
        job_id = str(row.get("raw_job_id") or "").strip()
        if not job_id:
            messagebox.showerror("Delete Job", "Unable to resolve selected job ID.")
            return
        should_delete = messagebox.askyesno("Delete Job", "Delete selected job?")
        if not should_delete:
            return
        result = self.job_control.delete_job(job_id)
        if not result.ok:
            messagebox.showerror("Delete Job", result.message)
            return
        if self.selected_job_id == job_id:
            self.selected_job_id = None
        self.refresh()
        messagebox.showinfo("Delete Job", result.message)

    def _show_preflight_report(self, report, *, title: str) -> None:
        lines: list[str] = []
        lines.append(f"Ready: {'YES' if report.ready else 'NO'}")
        lines.append("")
        if report.checks:
            lines.append("Checks:")
            lines.extend(f"- {line}" for line in report.checks)
            lines.append("")
        if report.warnings:
            lines.append("Warnings:")
            lines.extend(f"- {line}" for line in report.warnings)
            lines.append("")
        if report.blockers:
            lines.append("Blockers:")
            lines.extend(f"- {line}" for line in report.blockers)
        messagebox.showinfo(title, "\n".join(lines).strip())

    def _copy_selected_job_id(self) -> None:
        row = self.table.get_selected_row()
        if not row:
            messagebox.showwarning("Jobs", "Select a job first.")
            return
        raw = str(row.get("raw_job_id") or "").strip()
        copy_to_clipboard(self, raw, label="Job ID")

    def _selected_or_active_job_id(self) -> str | None:
        row = self.table.get_selected_row()
        if row:
            selected = str(row.get("raw_job_id") or "").strip()
            if selected:
                return selected
        active = self.job_control.active_job()
        if not active:
            return None
        return str(active.id)

    def _schedule_auto_refresh(self) -> None:
        if not self.winfo_exists():
            return
        self._auto_refresh_id = self.after(2000, self._auto_refresh_tick)

    def _auto_refresh_tick(self) -> None:
        if not self.winfo_exists():
            return
        self.refresh()
        self._schedule_auto_refresh()

    def _schedule_deferred_finish_watch(self) -> None:
        if not self.winfo_exists():
            return
        if self._deferred_finish_watch_id:
            try:
                self.after_cancel(self._deferred_finish_watch_id)
            except Exception:
                pass
        self._deferred_finish_watch_id = self.after(1200, self._deferred_finish_watch_tick)

    def _deferred_finish_watch_tick(self) -> None:
        if not self.winfo_exists():
            return
        if self.job_control.is_running():
            self._deferred_finish_watch_id = self.after(1200, self._deferred_finish_watch_tick)
            return

        self._deferred_finish_watch_id = None
        self.refresh()
        summary = self.job_control.last_deferred_summary() or {}
        if summary:
            completed = int(summary.get("completed", 0) or 0)
            phase2_succeeded = int(summary.get("phase2_succeeded", 0) or 0)
            phase3_succeeded = int(summary.get("phase3_succeeded", 0) or 0)
            skipped_cooldown = int(summary.get("skipped_cooldown", 0) or 0)
            failed_accounts = int(summary.get("failed_accounts", 0) or 0)
            no_eligible_accounts = bool(summary.get("no_eligible_accounts"))
            lines: list[str] = []

            if no_eligible_accounts:
                lines.append("No eligible deferred accounts found.")
            else:
                lines.append("Deferred pipeline finished.")

            lines.append(f"Skipped due to cooldown: {skipped_cooldown}")
            lines.append(f"Failed accounts: {failed_accounts}")
            lines.append(f"Completed: {completed}")
            lines.append(f"Phase 2 succeeded: {phase2_succeeded}")
            lines.append(f"Phase 3 succeeded: {phase3_succeeded}")

            cooldown_accounts = summary.get("cooldown_skipped_phone_keys")
            if isinstance(cooldown_accounts, list) and cooldown_accounts:
                resolved_accounts = [str(item).strip() for item in cooldown_accounts if str(item or "").strip()]
                if resolved_accounts:
                    preview = ", ".join(resolved_accounts[:3])
                    extra = len(resolved_accounts) - min(len(resolved_accounts), 3)
                    suffix = f" (+{extra} more)" if extra > 0 else ""
                    lines.append(f"Cooldown accounts: {preview}{suffix}")

            next_retry_at = str(summary.get("cooldown_next_retry_at") or "").strip()
            if skipped_cooldown > 0 and next_retry_at:
                lines.append(f"Next retry available at: {next_retry_at}")

            last_failed_reason = str(summary.get("last_failed_reason") or "").strip()
            if failed_accounts > 0:
                lines.append(f"Last reason: {last_failed_reason or 'unknown'}")

            messagebox.showinfo(
                "Run Deferred Pipeline",
                "\n".join(lines),
            )

    def _on_destroy(self, event) -> None:
        if event.widget is not self:
            return
        if self._auto_refresh_id:
            try:
                self.after_cancel(self._auto_refresh_id)
            except Exception:
                pass
            self._auto_refresh_id = None
        if self._deferred_finish_watch_id:
            try:
                self.after_cancel(self._deferred_finish_watch_id)
            except Exception:
                pass
            self._deferred_finish_watch_id = None

    def _friendly_status(self, status: str, stop_reason: str) -> str:
        token = str(status or "").strip().lower()
        if token == "running":
            return "Running"
        if token == "done":
            return "Completed"
        if token == "paused":
            return "Paused"
        if token == "pending":
            return "Pending"
        if token == "stopped":
            reason_label = self._friendly_stop_reason(stop_reason)
            if reason_label and reason_label != "-":
                return f"Stopped ({reason_label})"
            return "Stopped"
        return token.replace("_", " ").title() if token else "-"

    def _friendly_stop_reason(self, stop_reason: str) -> str:
        token = str(stop_reason or "").strip().lower()
        if not token or token == "-":
            return "-"
        stop_reason_map = {
            "target_reached": "Target reached",
            "no_number": "No numbers available",
            "no_balance": "No balance",
            "no_proxies": "No proxies available",
            "manual": "Manual stop",
            "manual_gui": "Manual stop",
            "retries_exhausted_after_hard_reset": "Retries exhausted",
            "max_attempts_reached": "Max attempts reached",
            "no_ldplayer_backend": "Runtime unavailable",
        }
        return stop_reason_map.get(token, token.replace("_", " "))


class _CreateJobDialog(tk.Toplevel):
    def __init__(self, parent: tk.Widget):
        super().__init__(parent)
        self.result: dict[str, object] | None = None
        self._parent = parent
        self.title("Create Job")
        self.geometry("420x320")
        self.resizable(False, False)
        self.transient(parent.winfo_toplevel())
        self.grab_set()
        self.configure(bg=APP_COLORS["panel"])

        self.name_var = tk.StringVar()
        self.target_var = tk.StringVar(value="1")
        self.session_var = tk.StringVar(value="both")
        self.max_attempts_var = tk.StringVar(value="6")

        body = tk.Frame(self, bg=APP_COLORS["panel"], padx=14, pady=12)
        body.pack(fill="both", expand=True)

        form = tk.Frame(body, bg=APP_COLORS["panel"])
        form.pack(fill="both", expand=True)

        self.name_entry = self._build_form_field(form, "Name", ttk.Entry(form, textvariable=self.name_var))
        self.target_entry = self._build_form_field(form, "Target Count", ttk.Entry(form, textvariable=self.target_var))

        self.session_combo = ttk.Combobox(
            form,
            textvariable=self.session_var,
            state="readonly",
            values=["both", "pyrogram", "telethon"],
        )
        self._build_form_field(form, "Session Type", self.session_combo)
        self.max_attempts_entry = self._build_form_field(
            form,
            "Max Attempts",
            ttk.Spinbox(form, from_=1, to=15, increment=1, textvariable=self.max_attempts_var, width=8),
        )
        tk.Label(
            form,
            text="How many total tries the system will make before stopping this target.",
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["muted"],
            anchor="w",
            justify="left",
            font=(FONT_FAMILY, 8),
            wraplength=360,
        ).pack(fill="x", pady=(0, 2))

        footer = tk.Frame(body, bg=APP_COLORS["panel"])
        footer.pack(fill="x", pady=(12, 0))
        ttk.Button(footer, text="Cancel", style="Secondary.TButton", command=self._on_cancel).pack(side="right")
        ttk.Button(footer, text="Create Job", style="Primary.TButton", command=self._on_create).pack(side="right", padx=(0, 8))

        self.bind("<Return>", self._on_enter)
        self.bind("<Escape>", self._on_escape)
        self.protocol("WM_DELETE_WINDOW", self._on_cancel)

        self.update_idletasks()
        self._center_over_parent()
        self.name_entry.focus_set()

    def _on_create(self) -> None:
        name = self.name_var.get().strip()
        target_raw = self.target_var.get().strip()
        session = self.session_var.get().strip().lower()
        max_attempts_raw = self.max_attempts_var.get().strip()

        if not name:
            messagebox.showerror("Create Job", "Name is required.", parent=self)
            self.name_entry.focus_set()
            return

        if not target_raw:
            messagebox.showerror("Create Job", "Target count is required.", parent=self)
            self.target_entry.focus_set()
            return

        try:
            target = int(target_raw)
        except Exception:
            messagebox.showerror("Create Job", "Target count must be a number.", parent=self)
            self.target_entry.focus_set()
            return

        if target < 1:
            messagebox.showerror("Create Job", "Target count must be at least 1.", parent=self)
            self.target_entry.focus_set()
            return

        if not session:
            messagebox.showerror("Create Job", "Session type is required.", parent=self)
            self.session_combo.focus_set()
            return

        if session not in {"both", "pyrogram", "telethon"}:
            messagebox.showerror("Create Job", "Unsupported session type.", parent=self)
            self.session_combo.focus_set()
            return

        if not max_attempts_raw:
            messagebox.showerror("Create Job", "Max attempts is required.", parent=self)
            self.max_attempts_entry.focus_set()
            return
        try:
            max_attempts = int(max_attempts_raw)
        except Exception:
            messagebox.showerror("Create Job", "Max attempts must be a number.", parent=self)
            self.max_attempts_entry.focus_set()
            return
        if max_attempts < 1 or max_attempts > 15:
            messagebox.showerror("Create Job", "Max attempts must be between 1 and 15.", parent=self)
            self.max_attempts_entry.focus_set()
            return

        self.result = {
            "name": name,
            "target_count": target,
            "session_type": session,
            "max_attempts": max_attempts,
        }
        self.destroy()

    def _on_cancel(self) -> None:
        self.result = None
        self.destroy()

    def _on_enter(self, _event=None) -> None:
        self._on_create()

    def _on_escape(self, _event=None) -> None:
        self._on_cancel()

    def _build_form_field(self, parent: tk.Widget, label: str, input_widget: tk.Widget):
        frame = tk.Frame(parent, bg=APP_COLORS["panel"])
        frame.pack(fill="x", pady=6)
        tk.Label(
            frame,
            text=label,
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["text"],
            anchor="w",
            font=(FONT_FAMILY, 9, "bold"),
        ).pack(fill="x", pady=(0, 4))
        input_widget.pack(fill="x")
        return input_widget

    def _center_over_parent(self) -> None:
        try:
            parent_win = self._parent.winfo_toplevel()
            parent_win.update_idletasks()
            px = parent_win.winfo_rootx()
            py = parent_win.winfo_rooty()
            pw = parent_win.winfo_width()
            ph = parent_win.winfo_height()

            ww = self.winfo_width()
            wh = self.winfo_height()
            x = px + max(0, (pw - ww) // 2)
            y = py + max(0, (ph - wh) // 2)
            self.geometry(f"{ww}x{wh}+{x}+{y}")
        except Exception:
            pass
