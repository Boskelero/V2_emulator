from __future__ import annotations

import os
from pathlib import Path

from app.features.fivesim import (
    FiveSimService,
    load_fivesim_config,
    create_account_record,
    list_orders,
    load_current_account_record,
    update_order_status,
    upsert_order,
    update_account_record,
    get_current_account,
)
from app.features.telegram.config import load_telegram_config
from app.jobs.service import load_current_job_record


class FiveSimMenu:
    def __init__(self, parent_menu):
        self.parent = parent_menu

    def show(self):
        cfg = load_fivesim_config()
        svc = FiveSimService(cfg)
        print("\n=== 5sim Tools ===")
        print("1) Check balance")
        print("2) Buy number")
        print("3) Check SMS for active order")
        print("4) Cancel order")
        print("5) Finish/mark success")
        print("6) Show stored active orders")
        print("q) Back")
        choice = input("Select 5sim action: ").strip().lower()
        if choice == "1":
            self._fivesim_balance(svc)
        elif choice == "2":
            self._fivesim_buy_number(svc, cfg)
        elif choice == "3":
            self._fivesim_check_sms(svc)
        elif choice == "4":
            self._fivesim_cancel_order(svc)
        elif choice == "5":
            self._fivesim_finish_order(svc)
        elif choice == "6":
            self._fivesim_show_orders()
        else:
            print("Back.")

    # 5sim helpers --------------------------------------------------------
    def _fivesim_balance(self, svc: FiveSimService) -> None:
        try:
            balance = svc.get_balance()
            if balance is None:
                print("Could not read balance.")
                return
            print(f"Balance: {balance}")
        except Exception as exc:
            print(f"5sim error: {exc}")

    def _fivesim_buy_number(self, svc: FiveSimService, cfg) -> None:
        country = input(f"Country [{cfg.default_country}]: ").strip() or cfg.default_country
        product = input(f"Product [{cfg.default_product}]: ").strip() or cfg.default_product
        operator = input(f"Operator [{cfg.default_operator}]: ").strip() or cfg.default_operator

        try:
            number = svc.get_number(country=country, product=product, operator=operator)
        except Exception as exc:
            print(f"5sim error: {exc}")
            return

        proxy_line = self._first_proxy_line()
        current_job = load_current_job_record() or {}
        job_id = current_job.get("id")
        session_type = (current_job.get("session_type") or "pyrogram") if current_job else "pyrogram"
        tg_pkg = load_telegram_config().package
        record_path = create_account_record(
            phone_number=number.phone_number,
            order_id=number.order_id or "unknown-order",
            proxy_line=proxy_line,
            package=tg_pkg,
            country=number.country or country,
            service=number.product or product,
            operator=number.operator or operator,
            price=number.price,
            status=number.status or "NUMBER_RESERVED",
            job_id=job_id,
            session_type=session_type,
            runtime_name=None,
            preserve=None,
            partial_reason=None,
            final_status=None,
        )
        upsert_order(number)
        print(f"Number: {number.phone_number} (order {number.order_id})")
        print(f"Account record: {record_path}")

    def _fivesim_check_sms(self, svc: FiveSimService) -> None:
        order_id, phone_key = self._resolve_order_id()
        if not order_id:
            print("No order selected.")
            return
        try:
            sms, code = svc.get_sms(order_id)
        except Exception as exc:
            print(f"5sim error: {exc}")
            return
        if not sms:
            print("No SMS yet.")
            return
        last = sms[-1]
        print(f"Latest SMS: {last.sender or 'unknown'} -> {last.text}")
        if code:
            print(f"Code: {code}")
        update_order_status(order_id, status="SMS_RECEIVED", sms=sms, code=code)
        if phone_key and code:
            update_account_record(
                phone_key,
                {"status": "CODE_RECEIVED", "telegram": {"code_received": True}, "sms_code": code},
            )

    def _fivesim_cancel_order(self, svc: FiveSimService) -> None:
        order_id, phone_key = self._resolve_order_id()
        if not order_id:
            print("No order selected.")
            return
        try:
            ok = svc.cancel_order(order_id)
        except Exception as exc:
            print(f"5sim error: {exc}")
            return
        update_order_status(order_id, status="CANCELED")
        if phone_key:
            update_account_record(phone_key, {"status": "CANCELED"})
        print("Canceled." if ok else "Cancel request sent (check status).")

    def _fivesim_finish_order(self, svc: FiveSimService) -> None:
        order_id, phone_key = self._resolve_order_id()
        if not order_id:
            print("No order selected.")
            return
        try:
            ok = svc.finish_order(order_id)
        except Exception as exc:
            print(f"5sim error: {exc}")
            return
        update_order_status(order_id, status="FINISHED")
        if phone_key:
            update_account_record(phone_key, {"status": "FINISHED"})
        print("Marked as finished." if ok else "Finish request sent (check status).")

    def _fivesim_show_orders(self) -> None:
        orders = list_orders(active_only=False)
        if not orders:
            print("No orders stored.")
            return
        print("Stored orders:")
        for o in orders:
            print(
                f"- {o.get('order_id')} {o.get('phone_number')} "
                f"{o.get('country')}/{o.get('operator')} {o.get('product')} "
                f"status={o.get('status')}"
            )

    def _resolve_order_id(self) -> tuple[str | None, str | None]:
        current = get_current_account() or {}
        phone_key = current.get("phone_key")
        if phone_key:
            record = load_current_account_record() or {}
            return record.get("order_id"), phone_key
        orders = list_orders(active_only=True)
        if not orders:
            return None, None
        if len(orders) == 1:
            o = orders[0]
            return o.get("order_id"), None
        print("Select order id:")
        for idx, o in enumerate(orders, start=1):
            print(f"{idx}) {o.get('order_id')} {o.get('phone_number')} status={o.get('status')}")
        choice = input("Enter number: ").strip()
        try:
            sel = int(choice) - 1
            if 0 <= sel < len(orders):
                o = orders[sel]
                return o.get("order_id"), None
        except Exception:
            pass
        return None, None

    def _first_proxy_line(self) -> str | None:
        proxy_path = Path("app/features/proxy/proxy-list.txt")
        if proxy_path.exists():
            for line in proxy_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line:
                    return line
        return None

    def _consume_proxy_line(self, proxy_line: str):
        proxy_path = Path("app/features/proxy/proxy-list.txt")
        if not proxy_path.exists():
            return
        lines = [ln for ln in proxy_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        try:
            lines.remove(proxy_line)
        except ValueError:
            if lines:
                lines = lines[1:]  # fallback: consume first
        proxy_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
