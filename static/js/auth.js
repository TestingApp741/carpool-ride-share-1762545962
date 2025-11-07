import { EventEmitter } from 'events';

const API_BASE_URL = '/api/auth';
const TOKEN_STORAGE_KEY = 'carpool_auth_token';
const USER_STORAGE_KEY = 'carpool_user_data';

class Auth extends EventEmitter {
  constructor() {
    super();
    this.token = null;
    this.user = null;
    this.isAuthenticated = false;
    this._loadSession();
  }

  _loadSession() {
    try {
      const token = sessionStorage.getItem(TOKEN_STORAGE_KEY);
      const userJson = sessionStorage.getItem(USER_STORAGE_KEY);
      if (token && userJson) {
        this.token = token;
        this.user = JSON.parse(userJson);
        this.isAuthenticated = true;
        this.emit('authChanged', { isAuthenticated: true, user: this.user });
      }
    } catch (err) {
      console.error('Failed to load auth session:', err);
      this._clearSession();
    }
  }

  _saveSession(token, user) {
    try {
      sessionStorage.setItem(TOKEN_STORAGE_KEY, token);
      sessionStorage.setItem(USER_STORAGE_KEY, JSON.stringify(user));
      this.token = token;
      this.user = user;
      this.isAuthenticated = true;
      this.emit('authChanged', { isAuthenticated: true, user });
    } catch (err) {
      console.error('Failed to save auth session:', err);
      this._clearSession();
    }
  }

  _clearSession() {
    try {
      sessionStorage.removeItem(TOKEN_STORAGE_KEY);
      sessionStorage.removeItem(USER_STORAGE_KEY);
    } catch (err) {
      console.error('Failed to clear auth session:', err);
    }
    this.token = null;
    this.user = null;
    this.isAuthenticated = false;
    this.emit('authChanged', { isAuthenticated: false, user: null });
  }

  async _request(endpoint, options = {}) {
    const headers = options.headers || {};
    headers['Content-Type'] = 'application/json';
    if (this.token) {
      headers['Authorization'] = `Bearer ${this.token}`;
    }
    const config = {
      ...options,
      headers,
    };
    try {
      const response = await fetch(`${API_BASE_URL}${endpoint}`, config);
      if (!response.ok) {
        const errorData = await response.json().catch(() => ({}));
        const error = new Error(errorData.message || 'Authentication request failed');
        error.status = response.status;
        error.data = errorData;
        throw error;
      }
      return await response.json();
    } catch (err) {
      if (err.name === 'TypeError') {
        // Network or CORS error
        throw new Error('Network error or server unreachable');
      }
      throw err;
    }
  }

  async register({ email, password, name }) {
    if (!email || !password || !name) {
      throw new Error('Email, password, and name are required for registration');
    }
    const payload = { email, password, name };
    const data = await this._request('/register', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
    if (data.token && data.user) {
      this._saveSession(data.token, data.user);
      return data.user;
    }
    throw new Error('Invalid registration response from server');
  }

  async login({ email, password }) {
    if (!email || !password) {
      throw new Error('Email and password are required for login');
    }
    const payload = { email, password };
    const data = await this._request('/login', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
    if (data.token && data.user) {
      this._saveSession(data.token, data.user);
      return data.user;
    }
    throw new Error('Invalid login response from server');
  }

  async logout() {
    try {
      await this._request('/logout', { method: 'POST' });
    } catch (err) {
      // Log but do not block logout flow
      console.warn('Logout request failed:', err);
    }
    this._clearSession();
  }

  async refreshToken() {
    if (!this.token) {
      throw new Error('No token available to refresh');
    }
    try {
      const data = await this._request('/refresh', { method: 'POST' });
      if (data.token && data.user) {
        this._saveSession(data.token, data.user);
        return data.user;
      }
      throw new Error('Invalid token refresh response');
    } catch (err) {
      this._clearSession();
      throw err;
    }
  }

  async socialLogin(provider, accessToken) {
    if (!provider || !accessToken) {
      throw new Error('Provider and access token are required for social login');
    }
    const payload = { provider, access_token: accessToken };
    const data = await this._request('/social-login', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
    if (data.token && data.user) {
      this._saveSession(data.token, data.user);
      return data.user;
    }
    throw new Error('Invalid social login response from server');
  }

  getAuthHeaders() {
    if (!this.token) return {};
    return { Authorization: `Bearer ${this.token}` };
  }

  getUser() {
    return this.user;
  }

  isLoggedIn() {
    return this.isAuthenticated;
  }
}

const authInstance = new Auth();

export default authInstance;