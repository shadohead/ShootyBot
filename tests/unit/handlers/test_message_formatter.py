from handlers.message_formatter import get_kicked_user_message, get_max_party_size_message


class TestMessageFormatterHelpers:
    """Test simple helper functions"""
    
    def test_get_kicked_user_message_single_user(self):
        """Test kicked user message with single user"""
        kicked_users = ["TestUser"]
        result = get_kicked_user_message(kicked_users)
        assert result == "Kicked: ['TestUser']"
    
    def test_get_kicked_user_message_multiple_users(self):
        """Test kicked user message with multiple users"""
        kicked_users = ["User1", "User2", "User3"]
        result = get_kicked_user_message(kicked_users)
        assert result == "Kicked: ['User1', 'User2', 'User3']"
    
    def test_get_kicked_user_message_empty_list(self):
        """Test kicked user message with empty list"""
        kicked_users = []
        result = get_kicked_user_message(kicked_users)
        assert result == "Kicked: []"
    
    def test_get_max_party_size_message(self):
        """Test party size message formatting"""
        result = get_max_party_size_message(5)
        assert result == "Current party size: 5"
        
        result = get_max_party_size_message(3)
        assert result == "Current party size: 3"
