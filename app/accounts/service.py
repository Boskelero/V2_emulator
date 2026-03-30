from app.accounts.models import Account


class AccountManager:
    """Placeholder for account lifecycle management."""

    def __init__(self, logger):
        self.logger = logger
        self.accounts: list[Account] = []  # TODO: persistence

    def add_account(self, account: Account) -> None:
        self.accounts.append(account)
        self.logger.info("Account added: %s", account.username)

    def all_accounts(self) -> list[Account]:
        return list(self.accounts)
