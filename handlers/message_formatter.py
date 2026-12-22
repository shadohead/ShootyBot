from typing import List


def get_kicked_user_message(kicked_usernames_list: List[str]) -> str:
    """Get message for kicked users"""
    return "Kicked: " + str(kicked_usernames_list)

def get_max_party_size_message(party_size: int) -> str:
    """Get message for party size setting"""
    return f"Current party size: {party_size}"
