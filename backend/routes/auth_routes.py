from flask import Blueprint, request, jsonify, current_app
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.exceptions import BadRequest, Unauthorized, InternalServerError

from backend.services.auth_service import AuthService, AuthenticationError, AuthorizationError
from models.user import User, OAuthProvider
from utils.validation import (
    validate_registration_data,
    validate_login_data,
    validate_token_refresh_data,
    validate_social_login_data,
)
from utils.gdpr import check_user_consent
from utils.encryption import sanitize_input_for_encryption

auth_routes = Blueprint('auth_routes', __name__)
auth_service = AuthService()


@auth_routes.route('/register', methods=['POST'])
def register():
    try:
        data = request.get_json(force=True)
        validate_registration_data(data)

        # Sanitize inputs before processing
        email = sanitize_input_for_encryption(data.get('email'))
        password = sanitize_input_for_encryption(data.get('password'))
        full_name = sanitize_input_for_encryption(data.get('full_name', ''))
        consent_given = data.get('consent', False)

        if not check_user_consent(consent_given):
            return jsonify({'error': 'User consent is required for registration.'}), 403

        user = auth_service.register_user(email=email, password=password, full_name=full_name, consent=consent_given)
        return jsonify({'message': 'Registration successful', 'user_id': user.id}), 201

    except BadRequest as e:
        current_app.logger.warning(f"Registration bad request: {e}")
        return jsonify({'error': 'Invalid registration data'}), 400
    except AuthenticationError as e:
        current_app.logger.info(f"Registration failed: {e}")
        return jsonify({'error': str(e)}), 409
    except SQLAlchemyError as e:
        current_app.logger.error(f"Database error during registration: {e}")
        return jsonify({'error': 'Internal server error'}), 500
    except Exception as e:
        current_app.logger.error(f"Unexpected error during registration: {e}")
        return jsonify({'error': 'Internal server error'}), 500


@auth_routes.route('/login', methods=['POST'])
def login():
    try:
        data = request.get_json(force=True)
        validate_login_data(data)

        email = sanitize_input_for_encryption(data.get('email'))
        password = sanitize_input_for_encryption(data.get('password'))

        user, tokens = auth_service.authenticate_user(email=email, password=password)
        return jsonify({
            'message': 'Login successful',
            'user_id': user.id,
            'access_token': tokens.access_token,
            'refresh_token': tokens.refresh_token,
        }), 200

    except BadRequest as e:
        current_app.logger.warning(f"Login bad request: {e}")
        return jsonify({'error': 'Invalid login data'}), 400
    except AuthenticationError as e:
        current_app.logger.info(f"Login failed: {e}")
        return jsonify({'error': 'Invalid email or password'}), 401
    except SQLAlchemyError as e:
        current_app.logger.error(f"Database error during login: {e}")
        return jsonify({'error': 'Internal server error'}), 500
    except Exception as e:
        current_app.logger.error(f"Unexpected error during login: {e}")
        return jsonify({'error': 'Internal server error'}), 500


@auth_routes.route('/logout', methods=['POST'])
def logout():
    try:
        auth_header = request.headers.get('Authorization', '')
        if not auth_header.startswith('Bearer '):
            raise Unauthorized('Missing or invalid authorization header')

        access_token = auth_header.split(' ', 1)[1]
        auth_service.logout_user(access_token)
        return jsonify({'message': 'Logout successful'}), 200

    except AuthorizationError as e:
        current_app.logger.info(f"Logout authorization error: {e}")
        return jsonify({'error': 'Invalid or expired token'}), 401
    except Exception as e:
        current_app.logger.error(f"Unexpected error during logout: {e}")
        return jsonify({'error': 'Internal server error'}), 500


@auth_routes.route('/refresh-token', methods=['POST'])
def refresh_token():
    try:
        data = request.get_json(force=True)
        validate_token_refresh_data(data)

        refresh_token = sanitize_input_for_encryption(data.get('refresh_token'))
        tokens = auth_service.refresh_tokens(refresh_token)
        return jsonify({
            'access_token': tokens.access_token,
            'refresh_token': tokens.refresh_token,
        }), 200

    except BadRequest as e:
        current_app.logger.warning(f"Token refresh bad request: {e}")
        return jsonify({'error': 'Invalid token refresh data'}), 400
    except AuthorizationError as e:
        current_app.logger.info(f"Token refresh failed: {e}")
        return jsonify({'error': 'Invalid or expired refresh token'}), 401
    except Exception as e:
        current_app.logger.error(f"Unexpected error during token refresh: {e}")
        return jsonify({'error': 'Internal server error'}), 500


@auth_routes.route('/social-login', methods=['POST'])
def social_login():
    try:
        data = request.get_json(force=True)
        validate_social_login_data(data)

        provider_str = data.get('provider')
        provider = OAuthProvider(provider_str)
        access_token = sanitize_input_for_encryption(data.get('access_token'))

        user, tokens = auth_service.social_authenticate(provider=provider, access_token=access_token)
        return jsonify({
            'message': 'Social login successful',
            'user_id': user.id,
            'access_token': tokens.access_token,
            'refresh_token': tokens.refresh_token,
        }), 200

    except BadRequest as e:
        current_app.logger.warning(f"Social login bad request: {e}")
        return jsonify({'error': 'Invalid social login data'}), 400
    except AuthenticationError as e:
        current_app.logger.info(f"Social login failed: {e}")
        return jsonify({'error': 'Social authentication failed'}), 401
    except SQLAlchemyError as e:
        current_app.logger.error(f"Database error during social login: {e}")
        return jsonify({'error': 'Internal server error'}), 500
    except Exception as e:
        current_app.logger.error(f"Unexpected error during social login: {e}")
        return jsonify({'error': 'Internal server error'}), 500