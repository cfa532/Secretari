"""Shared verification and handling for Apple production and sandbox notifications."""

import logging
from appstoreserverlibrary.models.Environment import Environment
from appstoreserverlibrary.signed_data_verifier import SignedDataVerifier
from runtime_config import SERVER_DIR
from utilities import Purchase

logger = logging.getLogger(__name__)


class AppleNotifications:
    def __init__(self):
        certificates = [path.read_bytes() for path in sorted((SERVER_DIR / "CA").glob("*.cer"))]
        if not certificates:
            raise ValueError("Apple root certificates are missing from server/CA")
        self.verifiers = {
            name: SignedDataVerifier(certificates, True, environment, "secretari.leither.uk", 6499114177)
            for name, environment in [("production", Environment.PRODUCTION), ("sandbox", Environment.SANDBOX)]
        }

    def handle(self, storage, environment, signed_payload):
        verifier = self.verifiers[environment]
        payload = verifier.verify_and_decode_notification(signed_payload)
        kind = payload.rawNotificationType
        if kind not in {"ONE_TIME_CHARGE", "SUBSCRIBED", "DID_RENEW"}:
            logger.info("Apple notification acknowledged: %s", kind)
            return
        if not payload.data or not payload.data.signedTransactionInfo:
            raise ValueError("Notification is missing its transaction")
        transaction = verifier.verify_and_decode_signed_transaction(payload.data.signedTransactionInfo)
        if not transaction.appAccountToken:
            raise ValueError("Transaction is missing its app account token")
        purchase = Purchase(
            notificationType=kind, productId=transaction.productId,
            originalTransactionId=transaction.originalTransactionId,
            originalPurchaseDate=transaction.originalPurchaseDate / 1000,
            transactionId=transaction.transactionId, purchaseDate=transaction.purchaseDate / 1000,
            quantity=transaction.quantity or 1,
        )
        account_id = str(transaction.appAccountToken).upper()
        if kind == "ONE_TIME_CHARGE":
            storage.recharge_user(account_id, purchase)
        else:
            storage.subscribed(account_id, purchase)
