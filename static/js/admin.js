import { showLoading, hideLoading, showError, clearError, debounce } from './ui_helpers.js';
import { sanitizeInput } from './security.js';
import { getCurrentUser, logoutUser } from './auth.js';
import { sanitizeCoordinates, isValidCoordinate } from '../utils/gps.js';

const AdminDashboard = (() => {
  // State management for admin dashboard
  const state = {
    users: [],
    rides: [],
    reports: [],
    disputes: [],
    currentUser: null,
    pollingIntervals: {},
  };

  // API endpoints
  const API = {
    users: '/api/admin/users',
    rides: '/api/admin/rides',
    reports: '/api/admin/reports',
    disputes: '/api/admin/disputes',
    userRoles: '/api/admin/roles',
    updateUserRole: (userId) => `/api/admin/users/${userId}/role`,
    updateRideStatus: (rideId) => `/api/admin/rides/${rideId}/status`,
    resolveReport: (reportId) => `/api/admin/reports/${reportId}/resolve`,
    resolveDispute: (disputeId) => `/api/admin/disputes/${disputeId}/resolve`,
  };

  // DOM elements cache
  const dom = {
    userTableBody: document.querySelector('#admin-users tbody'),
    rideTableBody: document.querySelector('#admin-rides tbody'),
    reportTableBody: document.querySelector('#admin-reports tbody'),
    disputeTableBody: document.querySelector('#admin-disputes tbody'),
    logoutBtn: document.querySelector('#admin-logout-btn'),
    tabs: document.querySelectorAll('.admin-tab'),
    tabContents: document.querySelectorAll('.admin-tab-content'),
    searchInputs: document.querySelectorAll('.admin-search-input'),
  };

  // Utility: Fetch wrapper with error handling and JSON parsing
  async function fetchJSON(url, options = {}) {
    try {
      const res = await fetch(url, options);
      if (!res.ok) {
        const errorData = await res.json().catch(() => ({}));
        throw new Error(errorData.message || `Request failed with status ${res.status}`);
      }
      return await res.json();
    } catch (error) {
      console.error('API fetch error:', error);
      showError(error.message || 'Network error occurred');
      throw error;
    }
  }

  // Sanitize and validate user input for role changes
  function validateRoleInput(role) {
    const validRoles = ['superadmin', 'moderator', 'support', 'viewer'];
    return validRoles.includes(role);
  }

  // Render functions for each entity table
  function renderUsers(users) {
    dom.userTableBody.innerHTML = '';
    if (!users.length) {
      dom.userTableBody.innerHTML = '<tr><td colspan="5" class="text-center">No users found.</td></tr>';
      return;
    }
    users.forEach(user => {
      const tr = document.createElement('tr');
      tr.dataset.userId = user.id;

      tr.innerHTML = `
        <td>${sanitizeInput(user.id)}</td>
        <td>${sanitizeInput(user.email)}</td>
        <td>${sanitizeInput(user.name)}</td>
        <td>
          <select aria-label="Change role for user ${sanitizeInput(user.email)}" class="user-role-select">
            <option value="superadmin" ${user.role === 'superadmin' ? 'selected' : ''}>Superadmin</option>
            <option value="moderator" ${user.role === 'moderator' ? 'selected' : ''}>Moderator</option>
            <option value="support" ${user.role === 'support' ? 'selected' : ''}>Support</option>
            <option value="viewer" ${user.role === 'viewer' ? 'selected' : ''}>Viewer</option>
          </select>
        </td>
        <td>${new Date(user.created_at).toLocaleString()}</td>
      `;
      dom.userTableBody.appendChild(tr);
    });
  }

  function renderRides(rides) {
    dom.rideTableBody.innerHTML = '';
    if (!rides.length) {
      dom.rideTableBody.innerHTML = '<tr><td colspan="7" class="text-center">No rides found.</td></tr>';
      return;
    }
    rides.forEach(ride => {
      const tr = document.createElement('tr');
      tr.dataset.rideId = ride.id;

      tr.innerHTML = `
        <td>${sanitizeInput(ride.id)}</td>
        <td>${sanitizeInput(ride.driver_name)}</td>
        <td>${sanitizeInput(ride.origin)}</td>
        <td>${sanitizeInput(ride.destination)}</td>
        <td>${new Date(ride.departure_time).toLocaleString()}</td>
        <td>
          <select aria-label="Change status for ride ${sanitizeInput(ride.id)}" class="ride-status-select">
            <option value="pending" ${ride.status === 'pending' ? 'selected' : ''}>Pending</option>
            <option value="confirmed" ${ride.status === 'confirmed' ? 'selected' : ''}>Confirmed</option>
            <option value="completed" ${ride.status === 'completed' ? 'selected' : ''}>Completed</option>
            <option value="cancelled" ${ride.status === 'cancelled' ? 'selected' : ''}>Cancelled</option>
          </select>
        </td>
        <td>${ride.passenger_count}</td>
      `;
      dom.rideTableBody.appendChild(tr);
    });
  }

  function renderReports(reports) {
    dom.reportTableBody.innerHTML = '';
    if (!reports.length) {
      dom.reportTableBody.innerHTML = '<tr><td colspan="6" class="text-center">No reports found.</td></tr>';
      return;
    }
    reports.forEach(report => {
      const tr = document.createElement('tr');
      tr.dataset.reportId = report.id;

      tr.innerHTML = `
        <td>${sanitizeInput(report.id)}</td>
        <td>${sanitizeInput(report.reporter_name)}</td>
        <td>${sanitizeInput(report.reported_user_name)}</td>
        <td>${sanitizeInput(report.reason)}</td>
        <td>${new Date(report.created_at).toLocaleString()}</td>
        <td>
          <button aria-label="Resolve report ${sanitizeInput(report.id)}" class="btn btn-sm btn-success resolve-report-btn">Resolve</button>
        </td>
      `;
      dom.reportTableBody.appendChild(tr);
    });
  }

  function renderDisputes(disputes) {
    dom.disputeTableBody.innerHTML = '';
    if (!disputes.length) {
      dom.disputeTableBody.innerHTML = '<tr><td colspan="6" class="text-center">No disputes found.</td></tr>';
      return;
    }
    disputes.forEach(dispute => {
      const tr = document.createElement('tr');
      tr.dataset.disputeId = dispute.id;

      tr.innerHTML = `
        <td>${sanitizeInput(dispute.id)}</td>
        <td>${sanitizeInput(dispute.user_name)}</td>
        <td>${sanitizeInput(dispute.ride_id)}</td>
        <td>${sanitizeInput(dispute.issue)}</td>
        <td>${new Date(dispute.created_at).toLocaleString()}</td>
        <td>
          <button aria-label="Resolve dispute ${sanitizeInput(dispute.id)}" class="btn btn-sm btn-success resolve-dispute-btn">Resolve</button>
        </td>
      `;
      dom.disputeTableBody.appendChild(tr);
    });
  }

  // Fetch and update functions for each entity
  async function fetchUsers() {
    showLoading();
    try {
      const users = await fetchJSON(API.users);
      state.users = users;
      renderUsers(users);
      clearError();
    } catch {
      // Error handled in fetchJSON
    } finally {
      hideLoading();
    }
  }

  async function fetchRides() {
    showLoading();
    try {
      const rides = await fetchJSON(API.rides);
      state.rides = rides;
      renderRides(rides);
      clearError();
    } catch {
      // Error handled in fetchJSON
    } finally {
      hideLoading();
    }
  }

  async function fetchReports() {
    showLoading();
    try {
      const reports = await fetchJSON(API.reports);
      state.reports = reports;
      renderReports(reports);
      clearError();
    } catch {
      // Error handled in fetchJSON
    } finally {
      hideLoading();
    }
  }

  async function fetchDisputes() {
    showLoading();
    try {
      const disputes = await fetchJSON(API.disputes);
      state.disputes = disputes;
      renderDisputes(disputes);
      clearError();
    } catch {
      // Error handled in fetchJSON
    } finally {
      hideLoading();
    }
  }

  // Event handlers
  async function onUserRoleChange(event) {
    if (!event.target.classList.contains('user-role-select')) return;
    const select = event.target;
    const tr = select.closest('tr');
    const userId = tr.dataset.userId;
    const newRole = select.value;

    if (!validateRoleInput(newRole)) {
      showError('Invalid role selected.');
      return;
    }

    showLoading();
    try {
      await fetchJSON(API.updateUserRole(userId), {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ role: newRole }),
      });
      clearError();
      // Update local state
      const user = state.users.find(u => u.id === userId);
      if (user) user.role = newRole;
    } catch {
      // Error handled in fetchJSON
    } finally {
      hideLoading();
    }
  }

  async function onRideStatusChange(event) {
    if (!event.target.classList.contains('ride-status-select')) return;
    const select = event.target;
    const tr = select.closest('tr');
    const rideId = tr.dataset.rideId;
    const newStatus = select.value;

    const validStatuses = ['pending', 'confirmed', 'completed', 'cancelled'];
    if (!validStatuses.includes(newStatus)) {
      showError('Invalid ride status selected.');
      return;
    }

    showLoading();
    try {
      await fetchJSON(API.updateRideStatus(rideId), {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ status: newStatus }),
      });
      clearError();
      // Update local state
      const ride = state.rides.find(r => r.id === rideId);
      if (ride) ride.status = newStatus;
    } catch {
      // Error handled in fetchJSON
    } finally {
      hideLoading();
    }
  }

  async function onResolveReportClick(event) {
    if (!event.target.classList.contains('resolve-report-btn')) return;
    const btn = event.target;
    const tr = btn.closest('tr');
    const reportId = tr.dataset.reportId;

    if (!confirm('Are you sure you want to resolve this report?')) return;

    showLoading();
    try {
      await fetchJSON(API.resolveReport(reportId), { method: 'POST' });
      clearError();
      // Remove resolved report from state and UI
      state.reports = state.reports.filter(r => r.id !== reportId);
      renderReports(state.reports);
    } catch {
      // Error handled in fetchJSON
    } finally {
      hideLoading();
    }
  }

  async function onResolveDisputeClick(event) {
    if (!event.target.classList.contains('resolve-dispute-btn')) return;
    const btn = event.target;
    const tr = btn.closest('tr');
    const disputeId = tr.dataset.disputeId;

    if (!confirm('Are you sure you want to resolve this dispute?')) return;

    showLoading();
    try {
      await fetchJSON(API.resolveDispute(disputeId), { method: 'POST' });
      clearError();
      // Remove resolved dispute from state and UI
      state.disputes = state.disputes.filter(d => d.id !== disputeId);
      renderDisputes(state.disputes);
    } catch {
      // Error handled in fetchJSON
    } finally {
      hideLoading();
    }
  }

  // Tab navigation handler
  function onTabClick(event) {
    const clickedTab = event.target.closest('.admin-tab');
    if (!clickedTab) return;

    dom.tabs.forEach(tab => tab.classList.remove('active'));
    dom.tabContents.forEach(content => content.classList.add('hidden'));

    clickedTab.classList.add('active');
    const targetId = clickedTab.dataset.target;
    const targetContent = document.querySelector(`#${targetId}`);
    if (targetContent) targetContent.classList.remove('hidden');
  }

  // Search filtering with debounce
  function filterTableRows(tableBody, query, columns) {
    const lowerQuery = query.trim().toLowerCase();
    if (!lowerQuery) {
      Array.from(tableBody.rows).forEach(row => (row.style.display = ''));
      return;
    }
    Array.from(tableBody.rows).forEach(row => {
      const text = columns.map(idx => row.cells[idx]?.textContent.toLowerCase() || '').join(' ');
      row.style.display = text.includes(lowerQuery) ? '' : 'none';
    });
  }

  const debouncedUserSearch = debounce((e) => {
    filterTableRows(dom.userTableBody, e.target.value, [1, 2, 3]);
  }, 300);

  const debouncedRideSearch = debounce((e) => {
    filterTableRows(dom.rideTableBody, e.target.value, [1, 2, 3]);
  }, 300);

  const debouncedReportSearch = debounce((e) => {
    filterTableRows(dom.reportTableBody, e.target.value, [1, 2, 3]);
  }, 300);

  const debouncedDisputeSearch = debounce((e) => {
    filterTableRows(dom.disputeTableBody, e.target.value, [1, 2, 3]);
  }, 300);

  // Initialize event listeners
  function initEventListeners() {
    // Role change delegation
    dom.userTableBody.addEventListener('change', onUserRoleChange);
    // Ride status change delegation
    dom.rideTableBody.addEventListener('change', onRideStatusChange);
    // Resolve buttons delegation
    dom.reportTableBody.addEventListener('click', onResolveReportClick);
    dom.disputeTableBody.addEventListener('click', onResolveDisputeClick);
    // Tab navigation
    dom.tabs.forEach(tab => tab.addEventListener('click', onTabClick));
    // Search inputs
    const userSearchInput = document.querySelector('#user-search');
    if (userSearchInput) userSearchInput.addEventListener('input', debouncedUserSearch);
    const rideSearchInput = document.querySelector('#ride-search');
    if (rideSearchInput) rideSearchInput.addEventListener('input', debouncedRideSearch);
    const reportSearchInput = document.querySelector('#report-search');
    if (reportSearchInput) reportSearchInput.addEventListener('input', debouncedReportSearch);
    const disputeSearchInput = document.querySelector('#dispute-search');
    if (disputeSearchInput) disputeSearchInput.addEventListener('input', debouncedDisputeSearch);
    // Logout
    if (dom.logoutBtn) dom.logoutBtn.addEventListener('click', () => {
      logoutUser().then(() => window.location.href = '/login').catch(err => showError('Logout failed.'));
    });
  }

  // Polling for real-time updates with exponential backoff
  function startPolling() {
    const pollFunctions = {
      users: fetchUsers,
      rides: fetchRides,
      reports: fetchReports,
      disputes: fetchDisputes,
    };

    Object.entries(pollFunctions).forEach(([key, fn]) => {
      let interval = 10000; // 10 seconds initial
      let timeoutId;

      const poll = async () => {
        try {
          await fn();
          interval = 10000; // reset interval on success
        } catch {
          interval = Math.min(interval * 2, 60000); // exponential backoff max 60s
        }
        timeoutId = setTimeout(poll, interval);
      };

      poll();
      state.pollingIntervals[key] = () => clearTimeout(timeoutId);
    });
  }

  // Stop all polling intervals
  function stopPolling() {
    Object.values(state.pollingIntervals).forEach(clearFn => clearFn());
    state.pollingIntervals = {};
  }

  // Initialization
  async function init() {
    try {
      state.currentUser = await getCurrentUser();
      if (!state.currentUser || !state.currentUser.isAdmin) {
        window.location.href = '/login';
        return;
      }
      initEventListeners();
      await Promise.all([fetchUsers(), fetchRides(), fetchReports(), fetchDisputes()]);
      startPolling();
    } catch (error) {
      showError('Failed to initialize admin dashboard.');
      console.error('AdminDashboard init error:', error);
    }
  }

  // Public API
  return {
    init,
    stopPolling,
  };
})();

document.addEventListener('DOMContentLoaded', () => {
  AdminDashboard.init();
});