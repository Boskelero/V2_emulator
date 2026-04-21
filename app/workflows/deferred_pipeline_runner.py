from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from app.workflows.mytelegram_phase2_runner import run_phase2_mytg_deferred_accounts
from app.workflows.session_phase3_runner import run_phase3_session_deferred_accounts

ACCOUNTS_ACTIVE_DIR = Path("data/accounts/active")
ACCOUNTS_SUCCESS_DIR = Path("data/accounts/success")
MYTG_PENDING_STATE = "MYTG_PENDING"
MYTG_API_FORM_PENDING_STATE = "MYTG_API_FORM_PENDING"
SESSION_PENDING_STATE = "SESSION_PENDING"
COMPLETE_STATE = "COMPLETE"
PHASE2_ELIGIBLE_STATES = {MYTG_PENDING_STATE, MYTG_API_FORM_PENDING_STATE}
PIPELINE_ELIGIBLE_STATES = {MYTG_PENDING_STATE, MYTG_API_FORM_PENDING_STATE, SESSION_PENDING_STATE, COMPLETE_STATE}


@dataclass
class DeferredPipelineSummary:
    selected: int = 0
    phase2_attempted: int = 0
    phase2_succeeded: int = 0
    phase3_attempted: int = 0
    phase3_succeeded: int = 0
    completed: int = 0
    skipped_complete: int = 0


def run_deferred_phase2_phase3_pipeline(
    parent_menu,
    *,
    max_accounts: Optional[int] = None,
    mode: str = "visible",
) -> DeferredPipelineSummary:
    runner = DeferredPipelineRunner(parent_menu=parent_menu, mode=mode)
    return runner.run(max_accounts=max_accounts)


class DeferredPipelineRunner:
    def __init__(self, *, parent_menu, mode: str = "visible"):
        self.parent = parent_menu
        self.logger = parent_menu.logger.getChild("deferred.pipeline")
        token = str(mode or "").strip().lower()
        self.mode = "visible" if token == "visible" else "headless"

    def run(self, *, max_accounts: Optional[int] = None) -> DeferredPipelineSummary:
        summary = DeferredPipelineSummary()
        self.logger.info("deferred_pipeline_start")
        runtime_owners, ambiguous_runtimes = self._collect_runtime_owners()

        items = self._load_pipeline_accounts()
        if max_accounts is not None and max_accounts > 0:
            items = items[:max_accounts]

        for account_path, data in items:
            phone_key = str(data.get("phone_key") or "").strip()
            if not phone_key:
                continue
            selected_state = str(data.get("state") or "").strip()
            summary.selected += 1
            self.logger.info(
                "deferred_pipeline_account_selected phone_key=%s state=%s",
                phone_key,
                selected_state or "unknown",
            )

            if selected_state == COMPLETE_STATE:
                summary.skipped_complete += 1
                self._finalize_account_success(phone_key=phone_key)
                self._finalize_job_if_target_reached(phone_key=phone_key, final_state=COMPLETE_STATE)
                self.logger.info("deferred_pipeline_complete phone_key=%s final_state=%s", phone_key, COMPLETE_STATE)
                continue

            runtime_name = str(data.get("runtime_name") or "").strip()
            if not self._verify_deferred_runtime_owner(
                phone_key=phone_key,
                runtime_name=runtime_name,
                runtime_owners=runtime_owners,
                ambiguous_runtimes=ambiguous_runtimes,
            ):
                self.logger.info(
                    "deferred_pipeline_complete phone_key=%s final_state=%s",
                    phone_key,
                    selected_state or "unknown",
                )
                continue

            state_after_phase2 = selected_state
            if selected_state in PHASE2_ELIGIBLE_STATES:
                self.logger.info("deferred_pipeline_phase2_start phone_key=%s", phone_key)
                summary.phase2_attempted += 1
                run_phase2_mytg_deferred_accounts(
                    self.parent,
                    max_accounts=1,
                    mode=self.mode,
                    phone_key=phone_key,
                )
                after_phase2 = self._load_account_json(account_path)
                state_after_phase2 = str(after_phase2.get("state") or "").strip()
                phase2_ok = state_after_phase2 == SESSION_PENDING_STATE
                phase2_reason = "none" if phase2_ok else self._extract_reason(after_phase2, default="phase2_not_advanced")
                self.logger.info(
                    "deferred_pipeline_phase2_result ok=%s reason=%s",
                    bool(phase2_ok),
                    phase2_reason,
                )
                if phase2_ok:
                    summary.phase2_succeeded += 1
                else:
                    self.logger.info(
                        "deferred_pipeline_complete phone_key=%s final_state=%s",
                        phone_key,
                        state_after_phase2 or "unknown",
                    )
                    continue

            final_state = state_after_phase2
            if state_after_phase2 == SESSION_PENDING_STATE:
                self.logger.info("deferred_pipeline_phase3_start phone_key=%s", phone_key)
                summary.phase3_attempted += 1
                run_phase3_session_deferred_accounts(
                    self.parent,
                    max_accounts=1,
                    phone_key=phone_key,
                )
                after_phase3 = self._load_account_json(account_path)
                final_state = str(after_phase3.get("state") or "").strip()
                phase3_ok = final_state == COMPLETE_STATE
                phase3_reason = "none" if phase3_ok else self._extract_reason(after_phase3, default="session_build_failed")
                self.logger.info(
                    "deferred_pipeline_phase3_result ok=%s reason=%s",
                    bool(phase3_ok),
                    phase3_reason,
                )
                if phase3_ok:
                    summary.phase3_succeeded += 1

            if final_state == COMPLETE_STATE:
                summary.completed += 1
                self._finalize_account_success(phone_key=phone_key)
                self._finalize_job_if_target_reached(phone_key=phone_key, final_state=final_state)
            self.logger.info("deferred_pipeline_complete phone_key=%s final_state=%s", phone_key, final_state or "unknown")

        return summary

    def _load_pipeline_accounts(self) -> list[tuple[Path, dict]]:
        items: list[tuple[Path, dict]] = []
        if not ACCOUNTS_ACTIVE_DIR.exists():
            return items
        for path in ACCOUNTS_ACTIVE_DIR.glob("*.json"):
            data = self._load_account_json(path)
            if not data:
                continue
            state = str(data.get("state") or "").strip()
            if state not in PIPELINE_ELIGIBLE_STATES:
                continue
            items.append((path, data))
        items.sort(key=lambda item: str((item[1] or {}).get("phone_key") or ""))
        return items

    def _extract_reason(self, data: dict, *, default: str) -> str:
        token = str(data.get("partial_reason") or data.get("final_status") or "").strip()
        return token or default

    def _load_account_json(self, path: Path) -> dict:
        try:
            payload = json.loads(path.read_text(encoding="utf-8") or "{}")
        except Exception:
            return {}
        return payload if isinstance(payload, dict) else {}

    def _collect_runtime_owners(self) -> tuple[dict[str, str], set[str]]:
        owners: dict[str, str] = {}
        ambiguous: set[str] = set()
        if not ACCOUNTS_ACTIVE_DIR.exists():
            return owners, ambiguous
        for path in ACCOUNTS_ACTIVE_DIR.glob("*.json"):
            data = self._load_account_json(path)
            if not data:
                continue
            if not data.get("preserve"):
                continue
            state = str(data.get("state") or "").strip()
            if state not in PIPELINE_ELIGIBLE_STATES:
                continue
            runtime_name = str(data.get("runtime_name") or "").strip()
            if not runtime_name:
                continue
            owner_phone_key = str(data.get("phone_key") or "").strip() or path.stem
            existing_owner = owners.get(runtime_name)
            if existing_owner and existing_owner != owner_phone_key:
                ambiguous.add(runtime_name)
                continue
            owners[runtime_name] = owner_phone_key
        return owners, ambiguous

    def _verify_deferred_runtime_owner(
        self,
        *,
        phone_key: str,
        runtime_name: str,
        runtime_owners: dict[str, str],
        ambiguous_runtimes: set[str],
    ) -> bool:
        if not runtime_name:
            self.logger.warning(
                "deferred_runtime_owner_check_failed phone_key=%s runtime_name=missing reason=runtime_missing",
                phone_key,
            )
            return False
        if runtime_name in ambiguous_runtimes:
            self.logger.warning(
                "deferred_runtime_owner_check_failed phone_key=%s runtime_name=%s reason=owner_conflict",
                phone_key,
                runtime_name,
            )
            return False
        owner_phone_key = str(runtime_owners.get(runtime_name) or "").strip()
        if not owner_phone_key:
            self.logger.warning(
                "deferred_runtime_owner_check_failed phone_key=%s runtime_name=%s reason=owner_missing",
                phone_key,
                runtime_name,
            )
            return False
        if owner_phone_key != phone_key:
            self.logger.warning(
                "deferred_runtime_owner_check_failed phone_key=%s runtime_name=%s reason=owner_mismatch owner_phone_key=%s",
                phone_key,
                runtime_name,
                owner_phone_key,
            )
            return False
        self.logger.info("deferred_runtime_owner_verified phone_key=%s runtime_name=%s", phone_key, runtime_name)
        return True

    def _finalize_account_success(self, *, phone_key: str) -> None:
        self.logger.info("account_finalize_success_start phone_key=%s", phone_key)
        src_account_path = ACCOUNTS_ACTIVE_DIR / f"{phone_key}.json"
        dst_account_path = ACCOUNTS_SUCCESS_DIR / f"{phone_key}.json"

        try:
            from app.features.fivesim.storage import move_account_to_success

            src_exists_before = src_account_path.exists()
            dst_exists_before = dst_account_path.exists()

            if src_exists_before:
                move_account_to_success(phone_key)

            src_exists_after = src_account_path.exists()
            dst_exists_after = dst_account_path.exists()
            if (not src_exists_after) and dst_exists_after:
                mode = "moved"
                if src_exists_before and dst_exists_before:
                    mode = "overwrote_existing_success"
                elif (not src_exists_before) and dst_exists_before:
                    mode = "already_in_success"
                self.logger.info(
                    "account_finalize_success_moved from=active to=success phone_key=%s mode=%s",
                    phone_key,
                    mode,
                )
                self.logger.info("account_finalize_success_done phone_key=%s", phone_key)
                return

            self.logger.warning(
                "account_finalize_success_failed phone_key=%s reason=post_check_failed src_exists=%s dst_exists=%s",
                phone_key,
                src_exists_after,
                dst_exists_after,
            )
        except Exception as exc:
            self.logger.warning("account_finalize_success_failed phone_key=%s reason=exception:%s", phone_key, exc)

    def _finalize_job_if_target_reached(self, *, phone_key: str, final_state: str) -> None:
        if final_state != COMPLETE_STATE:
            return
        job_service = getattr(self.parent, "job_service", None)
        if not job_service:
            return
        job = job_service.get_current_job()
        if not job:
            return
        if int(job.completed_count or 0) < int(job.target_count or 0):
            return
        job_service.update_job(job.id, status="done", stop_reason=None)
        self.logger.info(
            "deferred_pipeline_job_finalized phone_key=%s job_id=%s status=done stop_reason=none completed=%s target=%s",
            phone_key,
            job.id,
            job.completed_count,
            job.target_count,
        )
