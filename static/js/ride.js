import { sanitizeCoordinates, isValidCoordinate } from '../utils/gps.js';
import { showLoading, hideLoading, showError, clearError, debounce } from './ui_helpers.js';

const RideModule = (() => {
  // State
  let searchFilters = {
    origin: '',
    destination: '',
    date: '',
    time: '',
  };

  let liveTrackingInterval = null;
  let currentRideId = null;
  let liveTrackingObservers = [];

  // DOM Elements
  const searchForm = document.getElementById('ride-search-form');
  const searchResultsContainer = document.getElementById('ride-search-results');
  const createForm = document.getElementById('ride-create-form');
  const liveTrackingMapContainer = document.getElementById('live-tracking-map');
  const liveTrackingStatus = document.getElementById('live-tracking-status');

  // API Endpoints
  const API_BASE = '/api/rides';

  // Utility: Fetch wrapper with error handling
  async function apiFetch(url, options = {}) {
    try {
      const response = await fetch(url, {
        credentials: 'include',
        headers: {
          'Accept': 'application/json',
          'Content-Type': 'application/json',
          ...(options.headers || {}),
        },
        ...options,
      });
      if (!response.ok) {
        const errorData = await response.json().catch(() => ({}));
        const errorMsg = errorData.message || `API request failed with status ${response.status}`;
        throw new Error(errorMsg);
      }
      return await response.json();
    } catch (err) {
      console.error('API fetch error:', err);
      throw err;
    }
  }

  // Search Rides
  async function searchRides(filters) {
    clearError(searchResultsContainer);
    showLoading(searchResultsContainer);
    try {
      const params = new URLSearchParams();
      if (filters.origin) params.append('origin', filters.origin);
      if (filters.destination) params.append('destination', filters.destination);
      if (filters.date) params.append('date', filters.date);
      if (filters.time) params.append('time', filters.time);

      const data = await apiFetch(`${API_BASE}/search?${params.toString()}`);
      renderSearchResults(data.rides || []);
    } catch (err) {
      showError(searchResultsContainer, `Failed to search rides: ${err.message}`);
    } finally {
      hideLoading(searchResultsContainer);
    }
  }

  // Render search results
  function renderSearchResults(rides) {
    searchResultsContainer.innerHTML = '';
    if (!rides.length) {
      searchResultsContainer.textContent = 'No rides found matching your criteria.';
      return;
    }
    const fragment = document.createDocumentFragment();
    rides.forEach(ride => {
      const rideEl = document.createElement('div');
      rideEl.className = 'ride-result-item';
      rideEl.tabIndex = 0;
      rideEl.setAttribute('role', 'button');
      rideEl.setAttribute('aria-label', `Ride from ${ride.origin} to ${ride.destination} on ${ride.date} at ${ride.time}`);
      rideEl.innerHTML = `
        <div><strong>${ride.origin} → ${ride.destination}</strong></div>
        <div>Date: ${ride.date} Time: ${ride.time}</div>
        <div>Seats Available: ${ride.seats_available}</div>
      `;
      rideEl.addEventListener('click', () => loadRideDetail(ride.id));
      rideEl.addEventListener('keypress', e => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          loadRideDetail(ride.id);
        }
      });
      fragment.appendChild(rideEl);
    });
    searchResultsContainer.appendChild(fragment);
  }

  // Load Ride Detail and show in UI
  async function loadRideDetail(rideId) {
    clearError(searchResultsContainer);
    showLoading(searchResultsContainer);
    try {
      const ride = await apiFetch(`${API_BASE}/${rideId}`);
      renderRideDetail(ride);
    } catch (err) {
      showError(searchResultsContainer, `Failed to load ride details: ${err.message}`);
    } finally {
      hideLoading(searchResultsContainer);
    }
  }

  // Render Ride Detail UI
  function renderRideDetail(ride) {
    // Assuming a modal or detail container exists
    const detailContainer = document.getElementById('ride-detail-container');
    if (!detailContainer) return;

    detailContainer.innerHTML = `
      <h2>Ride Detail</h2>
      <p><strong>From:</strong> ${ride.origin}</p>
      <p><strong>To:</strong> ${ride.destination}</p>
      <p><strong>Date:</strong> ${ride.date}</p>
      <p><strong>Time:</strong> ${ride.time}</p>
      <p><strong>Seats Available:</strong> ${ride.seats_available}</p>
      <p><strong>Status:</strong> ${ride.status}</p>
      <button id="start-live-tracking-btn" ${ride.status !== 'ongoing' ? 'disabled' : ''}>Start Live Tracking</button>
    `;

    const startTrackingBtn = document.getElementById('start-live-tracking-btn');
    startTrackingBtn?.addEventListener('click', () => startLiveTracking(ride.id));
  }

  // Create Ride
  async function createRide(formData) {
    clearError(createForm);
    showLoading(createForm);
    try {
      // Validate coordinates if present
      const originLat = parseFloat(formData.get('origin_lat'));
      const originLng = parseFloat(formData.get('origin_lng'));
      const destLat = parseFloat(formData.get('destination_lat'));
      const destLng = parseFloat(formData.get('destination_lng'));

      if (
        !isValidCoordinate(originLat, originLng) ||
        !isValidCoordinate(destLat, destLng)
      ) {
        throw new Error('Invalid geographic coordinates provided.');
      }

      // Sanitize coordinates
      formData.set('origin_lat', sanitizeCoordinates(originLat));
      formData.set('origin_lng', sanitizeCoordinates(originLng));
      formData.set('destination_lat', sanitizeCoordinates(destLat));
      formData.set('destination_lng', sanitizeCoordinates(destLng));

      const payload = {};
      formData.forEach((value, key) => {
        payload[key] = value;
      });

      const createdRide = await apiFetch(API_BASE, {
        method: 'POST',
        body: JSON.stringify(payload),
      });

      alert('Ride created successfully!');
      createForm.reset();
      // Optionally redirect or update UI
      loadRideDetail(createdRide.id);
    } catch (err) {
      showError(createForm, `Failed to create ride: ${err.message}`);
    } finally {
      hideLoading(createForm);
    }
  }

  // Live Tracking: Observer pattern implementation
  function subscribeToLiveTracking(callback) {
    if (typeof callback === 'function') {
      liveTrackingObservers.push(callback);
    }
  }

  function unsubscribeFromLiveTracking(callback) {
    liveTrackingObservers = liveTrackingObservers.filter(cb => cb !== callback);
  }

  function notifyLiveTrackingObservers(location) {
    liveTrackingObservers.forEach(cb => {
      try {
        cb(location);
      } catch (err) {
        console.error('Live tracking observer error:', err);
      }
    });
  }

  // Start live tracking for a ride
  async function startLiveTracking(rideId) {
    if (liveTrackingInterval) {
      stopLiveTracking();
    }
    currentRideId = rideId;
    liveTrackingStatus.textContent = 'Starting live tracking...';

    try {
      // Initialize map and UI for live tracking
      initializeLiveTrackingMap();

      // Fetch initial ride location and update UI
      await updateLiveLocation();

      // Set interval to update location every 10 seconds
      liveTrackingInterval = setInterval(updateLiveLocation, 10000);
      liveTrackingStatus.textContent = 'Live tracking active';
    } catch (err) {
      liveTrackingStatus.textContent = `Live tracking failed: ${err.message}`;
      console.error('Live tracking start error:', err);
    }
  }

  // Stop live tracking
  function stopLiveTracking() {
    if (liveTrackingInterval) {
      clearInterval(liveTrackingInterval);
      liveTrackingInterval = null;
      liveTrackingStatus.textContent = 'Live tracking stopped';
      currentRideId = null;
      clearLiveTrackingMap();
    }
  }

  // Update live location from backend and notify observers
  async function updateLiveLocation() {
    if (!currentRideId) return;
    try {
      const locationData = await apiFetch(`${API_BASE}/${currentRideId}/location`);
      if (
        isValidCoordinate(locationData.latitude, locationData.longitude)
      ) {
        notifyLiveTrackingObservers(locationData);
        updateLiveTrackingMap(locationData);
      } else {
        throw new Error('Received invalid location data');
      }
    } catch (err) {
      liveTrackingStatus.textContent = `Error updating location: ${err.message}`;
      console.error('Live location update error:', err);
    }
  }

  // Map related functions (stub implementations, to be replaced with actual map library integration)
  let mapInstance = null;
  let markerInstance = null;

  function initializeLiveTrackingMap() {
    if (!liveTrackingMapContainer) return;
    liveTrackingMapContainer.innerHTML = '';
    // Example: Initialize map with a placeholder div or map library
    mapInstance = document.createElement('div');
    mapInstance.style.width = '100%';
    mapInstance.style.height = '300px';
    mapInstance.style.backgroundColor = '#e0e0e0';
    mapInstance.textContent = 'Map loading...';
    liveTrackingMapContainer.appendChild(mapInstance);
  }

  function updateLiveTrackingMap(location) {
    if (!mapInstance) return;
    // Replace placeholder text with coordinates for demo
    mapInstance.textContent = `Current Location: Lat ${location.latitude.toFixed(5)}, Lng ${location.longitude.toFixed(5)}`;
    // In real implementation, update marker position on map here
  }

  function clearLiveTrackingMap() {
    if (liveTrackingMapContainer) {
      liveTrackingMapContainer.innerHTML = '';
    }
    mapInstance = null;
    markerInstance = null;
  }

  // Event Handlers
  function onSearchFormSubmit(event) {
    event.preventDefault();
    const formData = new FormData(searchForm);
    searchFilters.origin = formData.get('origin')?.trim() || '';
    searchFilters.destination = formData.get('destination')?.trim() || '';
    searchFilters.date = formData.get('date') || '';
    searchFilters.time = formData.get('time') || '';
    searchRides(searchFilters);
  }

  function onCreateFormSubmit(event) {
    event.preventDefault();
    const formData = new FormData(createForm);
    createRide(formData);
  }

  // Initialization
  function init() {
    if (searchForm) {
      searchForm.addEventListener('submit', debounce(onSearchFormSubmit, 300));
    }
    if (createForm) {
      createForm.addEventListener('submit', onCreateFormSubmit);
    }
    // Optionally initialize other UI components or state here
  }

  // Public API
  return {
    init,
    searchRides,
    createRide,
    startLiveTracking,
    stopLiveTracking,
    subscribeToLiveTracking,
    unsubscribeFromLiveTracking,
  };
})();

export default RideModule;