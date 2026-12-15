"""Approval roles; physical plate actions retain their narrower previous scope."""
import config


def can_approve(member):
    if member is None or getattr(member, "bot", False):
        return False
    if member.id in config.SUPERUSER_IDS:
        return True
    if config.APPROVER_ROLE_IDS:
        return bool(set(config.APPROVER_ROLE_IDS) & {r.id for r in getattr(member, "roles", [])})
    return bool(config.APPROVER_ID and member.id == config.APPROVER_ID)


def can_clear_plate(member):
    # Zwolnienie stołu: każdy, kto może zatwierdzać (superuserzy, rola Drukarz z
    # APPROVER_ROLE_IDS), oraz dotychczasowy pojedynczy APPROVER_ID.
    if member is None or getattr(member, "bot", False):
        return False
    return can_approve(member) or bool(config.APPROVER_ID and member.id == config.APPROVER_ID)
