#      TippyTappyTypes is a minimal typing test software that sits in the corner of your screen while you work!
#      Copyright (C) 2026 Jon Evans
#
#      This program is free software: you can redistribute it and/or modify
#      it under the terms of the GNU General Public License as published by
#      the Free Software Foundation, either version 3 of the License, or
#      (at your option) any later version.
#
#      This program is distributed in the hope that it will be useful,
#      but WITHOUT ANY WARRANTY; without even the implied warranty of
#      MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#      GNU General Public License for more details.
#
#      You should have received a copy of the GNU General Public License
#      along with this program.  If not, see <https://www.gnu.org/licenses/>.


from typing import Optional, Dict, Any
import os
import json
import webbrowser
import time
import requests


class GoogleAuth:
    """Handles Google OAuth authentication via server proxy."""
    
    def __init__(
        self,
        oauth_server: str = "https://TippyTappyTypes-oauth.YOUR-SUBDOMAIN.workers.dev",
        token_path: str = "data/token.json"
    ) -> None:
        """
        Initialize Google authentication.
        
        Args:
            oauth_server: URL of OAuth proxy server
            token_path: Path to store token
        """
        self.oauth_server: str = oauth_server
        self.token_path: str = token_path
        self.access_token: Optional[str] = None
        self.refresh_token: Optional[str] = None
        self.user_email: Optional[str] = None
        self._load_tokens()
    
    def _load_tokens(self) -> None:
        """Load stored tokens from disk."""
        if os.path.exists(self.token_path):
            with open(self.token_path, 'r') as f:
                data: Dict[str, Any] = json.load(f)
                self.access_token = data.get('access_token')
                self.refresh_token = data.get('refresh_token')
                self.user_email = data.get('user_email')
    
    def _save_tokens(self) -> None:
        """Save tokens to disk."""
        os.makedirs(os.path.dirname(self.token_path), exist_ok=True)
        data: Dict[str, str] = {
            'access_token': self.access_token or '',
            'refresh_token': self.refresh_token or '',
            'user_email': self.user_email or ''
        }
        with open(self.token_path, 'w') as f:
            json.dump(data, f, indent=2)
    
    def login(self) -> bool:
        """
        Perform Google OAuth login via browser.
        
        Returns:
            True if login successful, False otherwise
        """
        if self.is_logged_in():
            return True
        if self.refresh_token and self._refresh_access_token():
            return True
        webbrowser.open(f"{self.oauth_server}/auth/start")
        self._show_login_dialog()
        return self._check_login_status()

    @staticmethod
    def _show_login_dialog() -> None:
        """Tell the user to finish the login in the browser."""
        from PySide6.QtWidgets import QMessageBox
        msg = QMessageBox()
        msg.setIcon(QMessageBox.Information)
        msg.setWindowTitle("Login in Progress")
        msg.setText(
            "Your browser has been opened for Google login.\n\n"
            "After completing login, the browser will show a success message.\n"
            "Click OK once you see the success message."
        )
        msg.exec()
    
    def _check_login_status(self) -> bool:
        """
        Check if login was successful.
        
        Returns:
            True if logged in, False otherwise
        """
        return self.is_logged_in()
    
    def _refresh_access_token(self) -> bool:
        """
        Refresh access token using refresh token.
        
        Returns:
            True if refresh successful, False otherwise
        """
        if not self.refresh_token:
            return False
        data = self._post_refresh()
        if data is None:
            return False
        self.access_token = data.get('access_token')
        self._save_tokens()
        self._get_user_info()
        return True

    def _post_refresh(self) -> Optional[Dict[str, Any]]:
        """POST the refresh token and return the JSON body, or None on failure."""
        try:
            response = requests.post(
                f"{self.oauth_server}/auth/refresh",
                json={'refresh_token': self.refresh_token},
                timeout=10
            )
            if response.status_code == 200:
                return response.json()
        except Exception:
            pass
        return None
    
    def _get_user_info(self) -> None:
        """Fetch user email from Google."""
        if not self.access_token:
            return
        data = self._fetch_user_info()
        if data is None:
            return
        self.user_email = data.get('email')
        self._save_tokens()

    def _fetch_user_info(self) -> Optional[Dict[str, Any]]:
        """GET the userinfo endpoint and return the JSON body, or None."""
        try:
            response = requests.get(
                f"{self.oauth_server}/auth/userinfo",
                headers={'Authorization': f'Bearer {self.access_token}'},
                timeout=10
            )
            if response.status_code == 200:
                return response.json()
        except Exception:
            pass
        return None
    
    def update_tokens(
        self,
        access_token: str,
        refresh_token: str,
        user_email: str
    ) -> None:
        """
        Update tokens from OAuth callback.
        
        Args:
            access_token: OAuth access token
            refresh_token: OAuth refresh token
            user_email: User email address
        """
        self.access_token = access_token
        self.refresh_token = refresh_token
        self.user_email = user_email
        self._save_tokens()
    
    def logout(self) -> None:
        """Logout and remove stored credentials."""
        if os.path.exists(self.token_path):
            os.remove(self.token_path)
        self.access_token = None
        self.refresh_token = None
        self.user_email = None
    
    def is_logged_in(self) -> bool:
        """
        Check if user is logged in.
        
        Returns:
            True if logged in, False otherwise
        """
        return self.access_token is not None
