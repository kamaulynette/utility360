from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify, send_file
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from functools import wraps
from pymongo import MongoClient
from bson.objectid import ObjectId
from datetime import datetime, timedelta
from itsdangerous import URLSafeTimedSerializer
import os
import random
import string
import logging

from config import Config
from utils.email_service import mail, send_invoice_notification, send_payment_confirmation, send_password_reset_email
from utils.pdf_generator import generate_invoice_pdf
from utils.mpesa_service import MPesaService, simulate_mpesa_payment
from database import ensure_payment_methods

import time
from pymongo import ReturnDocument
from collections import defaultdict


# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = Flask(__name__)

# Rate limiting storage (in-memory)
rate_limits = defaultdict(list)

app.config.from_object(Config)

# Initialize extensions
mail.init_app(app)

# Database connection
client = MongoClient(app.config['MONGO_URI'])
db = client.U360

# Create upload folders if they don't exist
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
os.makedirs(app.config['EXPORT_FOLDER'], exist_ok=True)

# Token serializer for password reset
serializer = URLSafeTimedSerializer(app.config['SECRET_KEY'])


# Helper function to generate meter numbers
def generate_meter_number(meter_type, property_name):
    prefix = property_name[:3].upper()
    type_char = meter_type[0].upper()

    if meter_type == 'water':
        number = ''.join(random.choices(string.digits, k=3))
        return f"{prefix}-{type_char}{number}"
    elif meter_type == 'gas':
        number = ''.join(random.choices(string.digits, k=5))
        return f"{prefix}-{type_char}{number}"
    elif meter_type == 'electricity':
        number = ''.join(random.choices(string.digits, k=7))
        return f"{prefix}-{type_char}{number}"
    else:
        number = ''.join(random.choices(string.digits, k=4))
        return f"{prefix}-{type_char}{number}"


def allowed_file(filename):
    """Check if file extension is allowed"""
    return '.' in filename and \
        filename.rsplit('.', 1)[1].lower() in app.config['ALLOWED_EXTENSIONS']


def generate_reset_token(email):
    """Generate password reset token"""
    return serializer.dumps(email, salt='password-reset-salt')


def verify_reset_token(token, expiration=3600):
    """Verify password reset token"""
    try:
        email = serializer.loads(token, salt='password-reset-salt', max_age=expiration)
        return email
    except:
        return None


# Decorators
def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            flash('Please login first', 'warning')
            return redirect(url_for('login'))
        return f(*args, **kwargs)

    return decorated_function


def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session or session.get('role') != 'admin':
            flash('Property Manager access required', 'danger')
            return redirect(url_for('login'))
        return f(*args, **kwargs)

    return decorated_function


def tenant_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session or session.get('role') != 'tenant':
            flash('Tenant access required', 'danger')
            return redirect(url_for('login'))
        return f(*args, **kwargs)

    return decorated_function



# ============================================
# RATE LIMITING DECORATOR
# ============================================
def rate_limit(max_calls, time_window):
    """Rate limiting decorator

    Args:
        max_calls: Maximum number of calls allowed
        time_window: Time window in seconds
    """
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            try:
                ip = request.remote_addr or 'unknown'
                key = f"rl:{ip}:{f.__name__}"
                now = time.time()

                # Get existing calls for this key
                window = rate_limits.get(key, [])

                # Remove expired timestamps
                window = [t for t in window if t > now - time_window]

                # Check if limit exceeded
                if len(window) >= max_calls:
                    logger.warning(f"Rate limit exceeded for {ip} on {f.__name__}")
                    return jsonify({
                        'success': False,
                        'error': 'Too many requests. Please wait a moment.'
                    }), 429

                # Add current timestamp
                window.append(now)
                rate_limits[key] = window

            except Exception as e:
                logger.error(f"Rate limiting error: {e}")
                # Continue even if rate limiting fails

            return f(*args, **kwargs)
        return decorated_function
    return decorator



# ============================================
# AUDIT LOGGING FUNCTION
# ============================================
def log_audit(admin_id, action, resource_type, status, details=None):
    """Log audit trail for important actions

    Args:
        admin_id: ObjectId of admin performing action
        action: Action performed (e.g., 'payment_verified')
        resource_type: Type of resource (e.g., 'payments')
        status: Status of action ('success' or 'failure')
        details: Optional dictionary with additional details
    """
    try:
        audit_entry = {
            'admin_id': admin_id,
            'action': action,
            'resource_type': resource_type,
            'status': status,
            'details': details or {},
            'timestamp': datetime.utcnow(),
            'ip_address': request.remote_addr if request else None,
            'user_agent': request.headers.get('User-Agent') if request else None
        }

        db.audit_logs.insert_one(audit_entry)
        logger.info(f"Audit log: {action} - {status}")

    except Exception as e:
        logger.error(f"Failed to log audit: {e}")


# Routes
@app.route('/')
def index():
    if 'user_id' in session:
        if session.get('role') == 'admin':
            return redirect(url_for('admin_dashboard'))
        else:
            return redirect(url_for('tenant_dashboard'))
    return redirect(url_for('login'))


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')

        user = db.users.find_one({'email': email})

        if user and check_password_hash(user['password'], password):
            session['user_id'] = str(user['_id'])
            session['email'] = user['email']
            session['role'] = user['role']
            session['full_name'] = user['full_name']

            flash('Login successful!', 'success')

            if user['role'] == 'admin':
                return redirect(url_for('admin_dashboard'))
            else:
                return redirect(url_for('tenant_dashboard'))
        else:
            flash('Invalid credentials', 'danger')

    return render_template('login.html')


@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        full_name = request.form.get('full_name', '').strip()
        phone = request.form.get('phone', '').strip()

        if db.users.find_one({'email': email}):
            flash('Email already registered', 'danger')
            return render_template('register.html')

        user_data = {
            'email': email,
            'password': generate_password_hash(password),
            'role': 'admin',
            'full_name': full_name,
            'phone': phone,
            'created_at': datetime.utcnow(),
            'is_active': True
        }

        result = db.users.insert_one(user_data)
        admin_id = result.inserted_id

        # Initialize payment methods for new admin
        ensure_payment_methods(admin_id)

        flash('Registration successful! Please login.', 'success')
        return redirect(url_for('login'))

    return render_template('register.html')


@app.route('/forgot-password', methods=['GET', 'POST'])
def forgot_password():
    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        user = db.users.find_one({'email': email})

        if user:
            token = generate_reset_token(email)
            db.password_resets.insert_one({
                'email': email,
                'token': token,
                'created_at': datetime.utcnow(),
                'expires_at': datetime.utcnow() + timedelta(hours=1),
                'used': False
            })

            try:
                send_password_reset_email(email, token, user['full_name'])
            except Exception as e:
                logger.error(f"Failed to send password reset email: {e}")

            flash('Password reset link has been sent to your email', 'success')
        else:
            flash('If that email exists, a reset link has been sent', 'info')

        return redirect(url_for('login'))

    return render_template('forgot_password.html')


@app.route('/reset-password/<token>', methods=['GET', 'POST'])
def reset_password(token):
    email = verify_reset_token(token)

    if not email:
        flash('Invalid or expired reset link', 'danger')
        return redirect(url_for('forgot_password'))

    reset_request = db.password_resets.find_one({'token': token, 'used': False})
    if not reset_request:
        flash('This reset link has already been used', 'warning')
        return redirect(url_for('forgot_password'))

    if request.method == 'POST':
        password = request.form.get('password')
        confirm_password = request.form.get('confirm_password')

        if password != confirm_password:
            flash('Passwords do not match', 'danger')
            return render_template('reset_password.html', token=token)

        if len(password) < 6:
            flash('Password must be at least 6 characters', 'danger')
            return render_template('reset_password.html', token=token)

        db.users.update_one(
            {'email': email},
            {'$set': {'password': generate_password_hash(password)}}
        )

        db.password_resets.update_one(
            {'token': token},
            {'$set': {'used': True, 'used_at': datetime.utcnow()}}
        )

        flash('Password reset successfully! Please login with your new password', 'success')
        return redirect(url_for('login'))

    return render_template('reset_password.html', token=token)


@app.route('/logout')
def logout():
    session.clear()
    flash('Logged out successfully', 'info')
    return redirect(url_for('login'))


# ADMIN ROUTES

# ADMIN DASHBOARD
@app.route('/admin/dashboard')
@admin_required
def admin_dashboard():
    """Admin dashboard with statistics and recent activity"""
    admin_id = ObjectId(session.get('user_id'))

    # Get counts
    properties_count = db.properties.count_documents({'owner_admin_id': admin_id})
    tenants_count = db.users.count_documents({'owner_admin_id': admin_id, 'role': 'tenant'})
    meters_count = db.meters.count_documents({'owner_admin_id': admin_id, 'is_assigned': True})
    pending_invoices = db.invoices.count_documents(
        {'owner_admin_id': admin_id, 'status': {'$in': ['pending', 'partial']}}
    )

    # Calculate revenue
    current_month_start = datetime(datetime.utcnow().year, datetime.utcnow().month, 1)

    total_revenue = 0
    outstanding_balance = 0

    all_invoices = list(db.invoices.find({'owner_admin_id': admin_id}))
    for invoice in all_invoices:
        paid_amount = invoice.get('total_amount', 0) - invoice.get('balance', 0)
        total_revenue += paid_amount
        outstanding_balance += invoice.get('balance', 0)

    monthly_invoices = list(db.invoices.find({
        'owner_admin_id': admin_id,
        'invoice_date': {'$gte': current_month_start}
    }))
    monthly_revenue = sum(inv.get('total_amount', 0) - inv.get('balance', 0) for inv in monthly_invoices)

    pending_payments = db.payments.count_documents({'owner_admin_id': admin_id, 'status': 'pending'})

    # Calculate units
    total_units = sum(p.get('units_count', 0) for p in db.properties.find({'owner_admin_id': admin_id}))
    occupied_units = tenants_count
    vacant_units = total_units - occupied_units

    occupancy_rate = (occupied_units / total_units * 100) if total_units > 0 else 0
    collection_rate = ((total_revenue / (total_revenue + outstanding_balance)) * 100) if (
                                                                                                     total_revenue + outstanding_balance) > 0 else 0

    stats = {
        'properties': properties_count,
        'tenants': tenants_count,
        'meters': meters_count,
        'pending_invoices': pending_invoices,
        'total_revenue': total_revenue,
        'monthly_revenue': monthly_revenue,
        'outstanding_balance': outstanding_balance,
        'pending_payments': pending_payments,
        'total_units': total_units,
        'occupied_units': occupied_units,
        'vacant_units': vacant_units,
        'occupancy_rate': occupancy_rate,
        'collection_rate': collection_rate
    }

    recent_readings = list(db.readings.find({'owner_admin_id': admin_id}).sort('reading_date', -1).limit(5))

    return render_template('admin/dashboard.html', stats=stats, readings=recent_readings)


# ADMIN PROFILE
@app.route('/admin/profile', methods=['GET', 'POST'])
@admin_required
def admin_profile():
    """Property Manager profile management"""
    admin_id = ObjectId(session.get('user_id'))
    admin = db.users.find_one({'_id': admin_id})

    if not admin:
        flash('Account not found', 'danger')
        return redirect(url_for('login'))

    if request.method == 'POST':
        full_name = request.form.get('full_name', '').strip()
        phone = request.form.get('phone', '').strip()

        if not full_name or not phone:
            flash('Please fill all required fields', 'warning')
            return render_template('admin/profile.html', admin=admin)

        db.users.update_one({'_id': admin_id}, {
            '$set': {
                'full_name': full_name,
                'phone': phone,
                'updated_at': datetime.utcnow()
            }
        })

        session['full_name'] = full_name
        flash('Profile updated successfully!', 'success')
        return redirect(url_for('admin_profile'))

    # Get statistics
    properties_count = db.properties.count_documents({'owner_admin_id': admin_id})
    tenants_count = db.users.count_documents({'owner_admin_id': admin_id, 'role': 'tenant'})
    total_revenue = sum(
        inv.get('total_amount', 0) - inv.get('balance', 0)
        for inv in db.invoices.find({'owner_admin_id': admin_id})
    )

    stats = {
        'properties': properties_count,
        'tenants': tenants_count,
        'total_revenue': total_revenue
    }

    return render_template('admin/profile.html', admin=admin, stats=stats)


@app.route('/admin/change-password', methods=['POST'])
@admin_required
def admin_change_password():
    """Change admin password"""
    admin_id = ObjectId(session.get('user_id'))
    admin = db.users.find_one({'_id': admin_id})

    if not admin:
        flash('Account not found', 'danger')
        return redirect(url_for('login'))

    current_password = request.form.get('current_password', '')
    new_password = request.form.get('new_password', '')
    confirm_password = request.form.get('confirm_password', '')

    if not check_password_hash(admin['password'], current_password):
        flash('Current password is incorrect', 'danger')
        return redirect(url_for('admin_profile'))

    if len(new_password) < 6:
        flash('New password must be at least 6 characters', 'warning')
        return redirect(url_for('admin_profile'))

    if new_password != confirm_password:
        flash('New passwords do not match', 'danger')
        return redirect(url_for('admin_profile'))

    db.users.update_one({'_id': admin_id}, {
        '$set': {
            'password': generate_password_hash(new_password),
            'updated_at': datetime.utcnow()
        }
    })

    flash('Password changed successfully!', 'success')
    return redirect(url_for('admin_profile'))


# PROPERTIES
@app.route('/admin/properties')
@admin_required
def properties():
    """View all properties"""
    admin_id = ObjectId(session.get('user_id'))
    properties = list(db.properties.find({'owner_admin_id': admin_id}))
    return render_template('admin/properties.html', properties=properties)


@app.route('/admin/properties/add', methods=['POST'])
@admin_required
def add_property():
    """Add new property"""
    admin_id = ObjectId(session.get('user_id'))

    property_data = {
        'owner_admin_id': admin_id,
        'property_name': request.form.get('property_name'),
        'address': request.form.get('address'),
        'property_type': request.form.get('property_type'),
        'unit_type': request.form.get('unit_type'),
        'units_count': int(request.form.get('units_count', 1)),
        'created_at': datetime.utcnow()
    }

    result = db.properties.insert_one(property_data)
    property_id = result.inserted_id

    # Create meters for each unit
    for unit_num in range(1, property_data['units_count'] + 1):
        for meter_type in ['water', 'electricity', 'gas']:
            meter_data = {
                'owner_admin_id': admin_id,
                'property_id': property_id,
                'meter_number': generate_meter_number(meter_type, property_data['property_name']),
                'meter_type': meter_type,
                'unit_number': f"{property_data['unit_type'].title()} {unit_num}",
                'last_reading': 0,
                'is_assigned': False,
                'created_at': datetime.utcnow()
            }
            db.meters.insert_one(meter_data)

    flash('Property added successfully!', 'success')
    return redirect(url_for('properties'))


# TENANTS
@app.route('/admin/tenants')
@admin_required
def tenants():
    """View all tenants"""
    admin_id = ObjectId(session.get('user_id'))
    tenants = list(db.users.find({'owner_admin_id': admin_id, 'role': 'tenant'}))

    for tenant in tenants:
        if tenant.get('property_id'):
            property_info = db.properties.find_one({'_id': tenant['property_id']})
            tenant['property_name'] = property_info['property_name'] if property_info else 'N/A'

    properties = list(db.properties.find({'owner_admin_id': admin_id}))
    return render_template('admin/tenants.html', tenants=tenants, properties=properties)


@app.route('/admin/tenants/add', methods=['POST'])
@admin_required
def add_tenant():
    """Add new tenant with rent amount - FIXED"""
    try:
        admin_id = ObjectId(session.get('user_id'))

        # Get and validate form data
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        full_name = request.form.get('full_name', '').strip()
        phone = request.form.get('phone', '').strip()
        property_id = request.form.get('property_id', '').strip()
        unit_number = request.form.get('unit_number', '').strip()
        rent_amount = request.form.get('rent_amount', '0')

        # Validation
        if not all([email, password, full_name, phone, property_id, unit_number]):
            flash('All fields are required', 'danger')
            return redirect(url_for('tenants'))

        # Check if email already exists
        if db.users.find_one({'email': email}):
            flash('Email already registered', 'danger')
            return redirect(url_for('tenants'))

        try:
            rent_amount = float(rent_amount)
        except ValueError:
            flash('Invalid rent amount', 'danger')
            return redirect(url_for('tenants'))

        tenant_data = {
            'email': email,
            'password': generate_password_hash(password),
            'role': 'tenant',
            'full_name': full_name,
            'phone': phone,
            'property_id': ObjectId(property_id),
            'unit_number': unit_number,
            'rent_amount': rent_amount,
            'owner_admin_id': admin_id,
            'is_active': True,
            'credit_balance': 0.0,
            'created_at': datetime.utcnow()
        }

        result = db.users.insert_one(tenant_data)
        tenant_id = result.inserted_id

        # Assign meters to tenant
        db.meters.update_many(
            {
                'property_id': ObjectId(property_id),
                'unit_number': unit_number,
                'is_assigned': False
            },
            {
                '$set': {
                    'tenant_id': tenant_id,
                    'is_assigned': True
                }
            }
        )

        flash(f'Tenant added successfully with monthly rent of KES {rent_amount:.2f}!', 'success')
    except Exception as e:
        logger.error(f"Error adding tenant: {e}")
        flash(f'Error adding tenant: {str(e)}', 'danger')

    return redirect(url_for('tenants'))


@app.route('/admin/tenants/<tenant_id>/delete', methods=['POST'])
@admin_required
def delete_tenant(tenant_id):
    """Delete/remove a tenant"""
    try:
        admin_id = ObjectId(session.get('user_id'))
        tenant = db.users.find_one({'_id': ObjectId(tenant_id), 'owner_admin_id': admin_id})

        if not tenant:
            flash('Tenant not found', 'danger')
            return redirect(url_for('tenants'))

        # Unassign meters but keep readings
        db.meters.update_many(
            {'tenant_id': ObjectId(tenant_id)},
            {
                '$set': {'is_assigned': False},
                '$unset': {'tenant_id': ''}
            }
        )

        # Mark tenant as inactive instead of deleting (preserves history)
        db.users.update_one(
            {'_id': ObjectId(tenant_id)},
            {'$set': {'is_active': False, 'deleted_at': datetime.utcnow()}}
        )

        flash(f'Tenant {tenant["full_name"]} removed successfully. Unit is now vacant.', 'success')
    except Exception as e:
        logger.error(f"Error deleting tenant: {e}")
        flash('Error removing tenant', 'danger')

    return redirect(url_for('tenants'))


@app.route('/admin/tenants/<tenant_id>/update-rent', methods=['POST'])
@admin_required
def update_tenant_rent(tenant_id):
    """Update tenant rent amount"""
    try:
        admin_id = ObjectId(session.get('user_id'))
        rent_amount = float(request.form.get('rent_amount', 0))

        db.users.update_one(
            {'_id': ObjectId(tenant_id), 'owner_admin_id': admin_id},
            {'$set': {'rent_amount': rent_amount, 'updated_at': datetime.utcnow()}}
        )

        flash('Rent amount updated successfully!', 'success')
    except Exception as e:
        logger.error(f"Error updating rent: {e}")
        flash('Error updating rent amount', 'danger')

    return redirect(url_for('tenants'))


# METERS
@app.route('/admin/meters')
@admin_required
def meters():
    """View all meters"""
    admin_id = ObjectId(session.get('user_id'))
    all_meters = list(db.meters.find({'owner_admin_id': admin_id}))

    for meter in all_meters:
        if meter.get('tenant_id'):
            tenant = db.users.find_one({'_id': meter['tenant_id']})
            meter['tenant_name'] = tenant['full_name'] if tenant else 'N/A'
        else:
            meter['tenant_name'] = 'Vacant'

        property_info = db.properties.find_one({'_id': meter['property_id']})
        meter['property_name'] = property_info['property_name'] if property_info else 'N/A'

    return render_template('admin/meters.html', meters=all_meters)


@app.route('/admin/meters/reset/<meter_id>', methods=['POST'])
@admin_required
def reset_meter(meter_id):
    """Reset meter reading to zero"""
    admin_id = ObjectId(session.get('user_id'))

    meter = db.meters.find_one({'_id': ObjectId(meter_id), 'owner_admin_id': admin_id})

    if not meter:
        flash('Meter not found', 'danger')
        return redirect(url_for('meters'))

    # Archive the old reading
    if meter.get('last_reading', 0) > 0:
        db.meter_resets.insert_one({
            'owner_admin_id': admin_id,
            'meter_id': ObjectId(meter_id),
            'meter_number': meter['meter_number'],
            'old_reading': meter['last_reading'],
            'reset_date': datetime.utcnow(),
            'reset_by': session.get('full_name'),
            'tenant_id': meter.get('tenant_id'),
            'reason': request.form.get('reason', 'Manual reset by admin')
        })

    # Reset the meter
    db.meters.update_one(
        {'_id': ObjectId(meter_id)},
        {'$set': {'last_reading': 0, 'reset_date': datetime.utcnow()}}
    )

    flash(f'Meter {meter["meter_number"]} reset successfully!', 'success')
    return redirect(url_for('meters'))


# READINGS
@app.route('/admin/readings')
@admin_required
def readings():
    """View all readings"""
    admin_id = ObjectId(session.get('user_id'))
    all_readings = list(db.readings.find({'owner_admin_id': admin_id}).sort('reading_date', -1))
    assigned_meters = list(db.meters.find({'owner_admin_id': admin_id, 'is_assigned': True}))

    # Enrich readings with invoice payment status
    for reading in all_readings:
        # Get the current month for this reading
        reading_month = reading['reading_date'].strftime('%Y%m')
        
        # Find utility invoice for this tenant in this month
        utility_invoice = db.invoices.find_one({
            'owner_admin_id': admin_id,
            'tenant_id': reading.get('tenant_id'),
            'invoice_type': 'utility',
            'invoice_number': {'$regex': f'^INV-{reading_month}'}
        })
        
        if utility_invoice:
            reading['invoice_status'] = utility_invoice['status']
            reading['invoice_balance'] = utility_invoice['balance']
            reading['invoice_number'] = utility_invoice['invoice_number']
        else:
            reading['invoice_status'] = 'unpaid'
            reading['invoice_balance'] = None
            reading['invoice_number'] = None

    return render_template('admin/readings.html', readings=all_readings, meters=assigned_meters)


@app.route('/admin/readings/add', methods=['POST'])
@admin_required
def add_reading():
    """Add new meter reading"""
    admin_id = ObjectId(session.get('user_id'))
    meter_id = ObjectId(request.form.get('meter_id'))
    current_reading = float(request.form.get('current_reading'))

    meter = db.meters.find_one({'_id': meter_id, 'owner_admin_id': admin_id})

    if not meter:
        flash('Meter not found', 'danger')
        return redirect(url_for('readings'))

    previous_reading = meter.get('last_reading', 0)
    consumption = current_reading - previous_reading

    if consumption < 0:
        flash('Current reading cannot be less than previous reading', 'danger')
        return redirect(url_for('readings'))

    reading_data = {
        'owner_admin_id': admin_id,
        'meter_id': meter_id,
        'meter_number': meter['meter_number'],
        'meter_type': meter['meter_type'],
        'tenant_id': meter.get('tenant_id'),
        'property_id': meter['property_id'],
        'previous_reading': previous_reading,
        'current_reading': current_reading,
        'consumption': consumption,
        'reading_date': datetime.utcnow(),
        'created_at': datetime.utcnow()
    }

    db.readings.insert_one(reading_data)

    db.meters.update_one(
        {'_id': meter_id},
        {'$set': {'last_reading': current_reading}}
    )

    flash('Reading recorded successfully!', 'success')
    return redirect(url_for('readings'))


# RATES
@app.route('/admin/rates')
@admin_required
def rates():
    """View utility rates"""
    admin_id = ObjectId(session.get('user_id'))
    rates = list(db.rates.find({'owner_admin_id': admin_id}))

    if not rates:
        default_rates = [
            {'owner_admin_id': admin_id, 'utility_type': 'water', 'rate_per_unit': 50.0, 'currency': 'KES'},
            {'owner_admin_id': admin_id, 'utility_type': 'electricity', 'rate_per_unit': 20.0, 'currency': 'KES'},
            {'owner_admin_id': admin_id, 'utility_type': 'gas', 'rate_per_unit': 100.0, 'currency': 'KES'}
        ]
        db.rates.insert_many(default_rates)
        rates = default_rates

    return render_template('admin/rates.html', rates=rates)


@app.route('/admin/rates/update', methods=['POST'])
@admin_required
def update_rates():
    """Update utility rates"""
    admin_id = ObjectId(session.get('user_id'))

    water_rate = float(request.form.get('water_rate'))
    electricity_rate = float(request.form.get('electricity_rate'))
    gas_rate = float(request.form.get('gas_rate'))

    db.rates.update_one(
        {'owner_admin_id': admin_id, 'utility_type': 'water'},
        {'$set': {'rate_per_unit': water_rate}},
        upsert=True
    )

    db.rates.update_one(
        {'owner_admin_id': admin_id, 'utility_type': 'electricity'},
        {'$set': {'rate_per_unit': electricity_rate}},
        upsert=True
    )

    db.rates.update_one(
        {'owner_admin_id': admin_id, 'utility_type': 'gas'},
        {'$set': {'rate_per_unit': gas_rate}},
        upsert=True
    )

    flash('Rates updated successfully!', 'success')
    return redirect(url_for('rates'))


# INVOICES
@app.route('/admin/invoices')
@admin_required
def invoices():
    """View all invoices"""
    from datetime import datetime
    admin_id = ObjectId(session.get('user_id'))
    invoices = list(db.invoices.find({'owner_admin_id': admin_id}).sort('invoice_date', -1))

    for invoice in invoices:
        tenant = db.users.find_one({'_id': invoice['tenant_id']})
        invoice['tenant_name'] = tenant['full_name'] if tenant else 'Unknown'
        
        # Ensure dates are datetime objects
        if isinstance(invoice.get('invoice_date'), str):
            invoice['invoice_date'] = datetime.fromisoformat(invoice['invoice_date'])
        if isinstance(invoice.get('due_date'), str):
            invoice['due_date'] = datetime.fromisoformat(invoice['due_date'])

    return render_template('admin/invoices.html', invoices=invoices, now=datetime.now())


@app.route('/admin/invoices/generate', methods=['POST'])
@admin_required
def generate_invoices():
    """Generate invoices for all tenants - FIXED to check meter readings after reset
    
    Accepts form parameter 'invoice_type':
    - 'both' (default): Generate both rent and utility invoices
    - 'rent': Generate only rent invoices
    - 'utility': Generate only utility invoices
    """
    try:
        admin_id = ObjectId(session.get('user_id'))
        invoice_type_filter = request.form.get('invoice_type', 'both')
        
        tenants = list(db.users.find({'owner_admin_id': admin_id, 'role': 'tenant'}))
        generated = 0
        skipped = 0
        skipped_details = []

        current_month = datetime.utcnow().strftime('%Y%m')
        current_date = datetime.utcnow()
        billing_period_start = datetime(current_date.year, current_date.month, 1)

        if current_date.month == 12:
            billing_period_end = datetime(current_date.year + 1, 1, 1)
        else:
            billing_period_end = datetime(current_date.year, current_date.month + 1, 1)

        existing_invoices = list(db.invoices.find({
            'owner_admin_id': admin_id,
            'invoice_number': {'$regex': f'^INV-{current_month}'}
        }).sort('invoice_number', -1).limit(1))

        if existing_invoices:
            last_num = int(existing_invoices[0]['invoice_number'].split('-')[-1])
            counter = last_num + 1
        else:
            counter = 1

        for tenant in tenants:
            tenant_name = tenant['full_name']

            # Determine invoice type suffix based on filter (R for rent, U for utility, or both)
            # This is used to check for duplicates of only the type we're generating
            type_suffixes = []
            if invoice_type_filter in ['both', 'rent']:
                type_suffixes.append('R')
            if invoice_type_filter in ['both', 'utility']:
                type_suffixes.append('U')

            # Check if invoice ALREADY EXISTS for THIS TYPE THIS MONTH (prevent duplicates)
            # But only check for the invoice types we're about to generate
            duplicate_found = False
            for suffix in type_suffixes:
                existing_invoice = db.invoices.find_one({
                    'owner_admin_id': admin_id,
                    'tenant_id': tenant['_id'],
                    'invoice_number': {'$regex': f'^INV-{current_month}-{suffix}'}
                })
                if existing_invoice:
                    skipped += 1
                    skipped_details.append(f"{tenant_name} - {suffix}{'rent' if suffix == 'R' else 'utility'} invoice already generated this month ({existing_invoice['invoice_number']})")
                    logger.info(f"Skipped {tenant_name} - {suffix} invoice already generated for {current_month}")
                    duplicate_found = True
                    break
            
            if duplicate_found:
                continue

            meters = list(db.meters.find({'tenant_id': tenant['_id']}))

            if not meters:
                skipped += 1
                skipped_details.append(f"{tenant_name} - no meters assigned")
                continue

            # SEPARATE RENT AND UTILITIES
            rent_line_items = []
            utility_line_items = []
            rent_subtotal = 0
            utility_subtotal = 0

            # Add rent
            rent_amount = tenant.get('rent_amount', 0)
            if rent_amount > 0:
                rent_line_items.append({
                    'description': f"Monthly Rent - {tenant.get('unit_number', 'N/A')}",
                    'consumption': 1,
                    'rate': rent_amount,
                    'amount': rent_amount,
                    'type': 'rent'
                })
                rent_subtotal += rent_amount

            # Add utilities - CHECK FOR READINGS AFTER METER RESET
            # Group utilities by type (water, gas, electricity, etc.)
            utilities_by_type = {}
            
            for meter in meters:
                # Get the last reset date for this meter
                meter_reset_date = meter.get('reset_date')

                # If meter was reset, only consider readings AFTER the reset
                if meter_reset_date:
                    readings = list(db.readings.find({
                        'meter_id': meter['_id'],
                        'reading_date': {
                            '$gte': meter_reset_date,  # Only readings after reset
                            '$gte': billing_period_start,
                            '$lt': billing_period_end
                        }
                    }).sort('reading_date', -1).limit(1))
                else:
                    # No reset date, use normal logic
                    readings = list(db.readings.find({
                        'meter_id': meter['_id'],
                        'reading_date': {'$gte': billing_period_start, '$lt': billing_period_end}
                    }).sort('reading_date', -1).limit(1))

                if readings:
                    reading = readings[0]
                    consumption = reading['consumption']

                    if consumption <= 0:
                        continue

                    rate_doc = db.rates.find_one({'owner_admin_id': admin_id, 'utility_type': meter['meter_type']})
                    rate = rate_doc['rate_per_unit'] if rate_doc else 50.0

                    amount = consumption * rate
                    meter_type = meter['meter_type']

                    # Group by utility type
                    if meter_type not in utilities_by_type:
                        utilities_by_type[meter_type] = {
                            'line_items': [],
                            'subtotal': 0.0
                        }

                    utilities_by_type[meter_type]['line_items'].append({
                        'description': f"{meter_type.title()} - {meter['meter_number']}",
                        'consumption': consumption,
                        'rate': rate,
                        'amount': amount,
                        'type': 'utility'
                    })
                    utilities_by_type[meter_type]['subtotal'] += amount

            # Get payment deadline settings
            payment_settings = db.payment_settings.find_one({'owner_admin_id': admin_id})
            
            # Rent deadline: Always 30 days
            rent_due_date = datetime.utcnow() + timedelta(days=30)
            
            # Utility deadline: Use custom settings or default to immediate (0 days - due today)
            if payment_settings:
                util_deadline_days = payment_settings.get('utility_deadline_days', 0)
                util_deadline_hours = payment_settings.get('utility_deadline_hours', 0)
                util_deadline_minutes = payment_settings.get('utility_deadline_minutes', 0)
            else:
                util_deadline_days = 0
                util_deadline_hours = 0
                util_deadline_minutes = 0
            
            utility_due_date = datetime.utcnow() + timedelta(
                days=util_deadline_days,
                hours=util_deadline_hours,
                minutes=util_deadline_minutes
            )

            # Generate RENT invoice if rent exists AND invoice_type includes rent
            if rent_line_items and invoice_type_filter in ['both', 'rent']:
                invoice_number = f"INV-{current_month}-R-{counter:05d}"
                counter += 1

                rent_total = rent_subtotal
                
                # Apply credit balance to rent first
                credit_balance = tenant.get('credit_balance', 0)
                rent_credit_used = 0
                rent_balance_due = rent_total
                rent_status = 'pending'
                
                if credit_balance > 0:
                    if credit_balance >= rent_total:
                        rent_balance_due = 0
                        rent_credit_used = rent_total
                        rent_status = 'paid'
                        credit_balance -= rent_credit_used
                    else:
                        rent_balance_due = rent_total - credit_balance
                        rent_credit_used = credit_balance
                        rent_status = 'partial'
                        credit_balance = 0

                    if rent_credit_used > 0:
                        db.users.update_one(
                            {'_id': tenant['_id']},
                            {'$inc': {'credit_balance': -rent_credit_used}}
                        )

                invoice_data = {
                    'owner_admin_id': admin_id,
                    'tenant_id': tenant['_id'],
                    'property_id': tenant.get('property_id'),
                    'invoice_number': invoice_number,
                    'invoice_type': 'rent',
                    'invoice_date': datetime.utcnow(),
                    'due_date': rent_due_date,
                    'billing_period_start': billing_period_start,
                    'billing_period_end': billing_period_end,
                    'line_items': rent_line_items,
                    'subtotal': rent_subtotal,
                    'tax_amount': 0.0,
                    'total_amount': rent_total,
                    'credit_applied': rent_credit_used,
                    'balance': rent_balance_due,
                    'status': rent_status,
                    'created_at': datetime.utcnow()
                }

                db.invoices.insert_one(invoice_data)
                generated += 1

                try:
                    send_invoice_notification(
                        tenant['email'],
                        tenant['full_name'],
                        invoice_number,
                        f"{rent_balance_due:.2f}",
                        rent_due_date.strftime('%B %d, %Y')
                    )
                except Exception as e:
                    logger.error(f"Email notification failed: {e}")

            # Generate UTILITY invoices - one per utility type
            if utilities_by_type and invoice_type_filter in ['both', 'utility']:
                for utility_type, utility_data in utilities_by_type.items():
                    invoice_number = f"INV-{current_month}-{utility_type[0].upper()}-{counter:05d}"
                    counter += 1

                    utility_line_items = utility_data['line_items']
                    utility_subtotal = utility_data['subtotal']
                    utility_total = utility_subtotal
                    
                    # Apply remaining credit balance to this utility
                    utility_credit_used = 0
                    utility_balance_due = utility_total
                    utility_status = 'pending'
                    
                    if credit_balance > 0:
                        if credit_balance >= utility_total:
                            utility_balance_due = 0
                            utility_credit_used = utility_total
                            utility_status = 'paid'
                            credit_balance -= utility_credit_used
                        else:
                            utility_balance_due = utility_total - credit_balance
                            utility_credit_used = credit_balance
                            utility_status = 'partial'
                            credit_balance = 0

                        if utility_credit_used > 0:
                            db.users.update_one(
                                {'_id': tenant['_id']},
                                {'$inc': {'credit_balance': -utility_credit_used}}
                            )

                    invoice_data = {
                        'owner_admin_id': admin_id,
                        'tenant_id': tenant['_id'],
                        'property_id': tenant.get('property_id'),
                        'invoice_number': invoice_number,
                        'invoice_type': 'utility',
                        'utility_type': utility_type,
                        'invoice_date': datetime.utcnow(),
                        'due_date': utility_due_date,
                        'billing_period_start': billing_period_start,
                        'billing_period_end': billing_period_end,
                        'line_items': utility_line_items,
                        'subtotal': utility_subtotal,
                        'tax_amount': 0.0,
                        'total_amount': utility_total,
                        'credit_applied': utility_credit_used,
                        'balance': utility_balance_due,
                        'status': utility_status,
                        'created_at': datetime.utcnow()
                    }

                    db.invoices.insert_one(invoice_data)
                    generated += 1

                    try:
                        send_invoice_notification(
                            tenant['email'],
                            tenant['full_name'],
                            invoice_number,
                            f"{utility_balance_due:.2f}",
                            utility_due_date.strftime('%B %d, %Y')
                        )
                    except Exception as e:
                        logger.error(f"Email notification failed: {e}")

            # Skip if neither rent nor utilities
            if not rent_line_items and not utilities_by_type:
                skipped += 1
                skipped_details.append(f"{tenant_name} - no rent or consumption data")
                logger.info(f"Skipped {tenant_name} - no rent or consumption data")
                continue

        message = f'{generated} invoice(s) generated successfully!'
        if skipped > 0:
            message += f' {skipped} tenant(s) skipped.'
            logger.info(f"Skipped tenants: {', '.join(skipped_details)}")

        flash(message, 'success')
    except Exception as e:
        logger.error(f'Error generating invoices: {str(e)}')
        flash(f'Error generating invoices: {str(e)}', 'danger')

    return redirect(url_for('invoices'))


@app.route('/admin/invoices/selective', methods=['GET', 'POST'])
@admin_required
def selective_invoices():
    """Generate invoices for selected tenants - FIXED to check meter readings after reset
    
    Accepts form parameter 'invoice_type':
    - 'both' (default): Generate both rent and utility invoices
    - 'rent': Generate only rent invoices
    - 'utility': Generate only utility invoices
    """
    admin_id = ObjectId(session.get('user_id'))

    if request.method == 'POST':
        try:
            selected_tenant_ids = request.form.getlist('tenant_ids')
            invoice_type_filter = request.form.get('invoice_type', 'both')

            if not selected_tenant_ids:
                flash('Please select at least one tenant', 'warning')
                return redirect(url_for('selective_invoices'))

            generated = 0
            skipped = 0

            current_month = datetime.utcnow().strftime('%Y%m')
            current_date = datetime.utcnow()
            billing_period_start = datetime(current_date.year, current_date.month, 1)

            if current_date.month == 12:
                billing_period_end = datetime(current_date.year + 1, 1, 1)
            else:
                billing_period_end = datetime(current_date.year, current_date.month + 1, 1)

            existing_invoices = list(db.invoices.find({
                'owner_admin_id': admin_id,
                'invoice_number': {'$regex': f'^INV-{current_month}'}
            }).sort('invoice_number', -1).limit(1))

            if existing_invoices:
                last_num = int(existing_invoices[0]['invoice_number'].split('-')[-1])
                counter = last_num + 1
            else:
                counter = 1

            for tenant_id_str in selected_tenant_ids:
                try:
                    tenant_id = ObjectId(tenant_id_str)
                    tenant = db.users.find_one({'_id': tenant_id, 'owner_admin_id': admin_id})

                    if not tenant:
                        continue

                    # Determine invoice type suffix based on filter (R for rent, U for utility, or both)
                    # This is used to check for duplicates of only the type we're generating
                    type_suffixes = []
                    if invoice_type_filter in ['both', 'rent']:
                        type_suffixes.append('R')
                    if invoice_type_filter in ['both', 'utility']:
                        type_suffixes.append('U')

                    # Check if invoice ALREADY EXISTS for THIS TYPE THIS MONTH (prevent duplicates)
                    # But only check for the invoice types we're about to generate
                    duplicate_found = False
                    for suffix in type_suffixes:
                        existing_invoice = db.invoices.find_one({
                            'owner_admin_id': admin_id,
                            'tenant_id': tenant_id,
                            'invoice_number': {'$regex': f'^INV-{current_month}-{suffix}'}
                        })
                        if existing_invoice:
                            skipped += 1
                            duplicate_found = True
                            break
                    
                    if duplicate_found:
                        continue

                    meters = list(db.meters.find({'tenant_id': tenant_id}))

                    # SEPARATE RENT AND UTILITIES
                    rent_line_items = []
                    utilities_by_type = {}
                    rent_subtotal = 0

                    # Add rent
                    rent_amount = tenant.get('rent_amount', 0)
                    if rent_amount > 0:
                        rent_line_items.append({
                            'description': f"Monthly Rent - {tenant.get('unit_number', 'N/A')}",
                            'consumption': 1,
                            'rate': rent_amount,
                            'amount': rent_amount,
                            'type': 'rent'
                        })
                        rent_subtotal += rent_amount

                    # Add utilities - CHECK FOR READINGS AFTER METER RESET
                    # Group utilities by type (water, gas, electricity, etc.)
                    for meter in meters:
                        # Get the last reset date for this meter
                        meter_reset_date = meter.get('reset_date')

                        # If meter was reset, only consider readings AFTER the reset
                        if meter_reset_date:
                            readings = list(db.readings.find({
                                'meter_id': meter['_id'],
                                'reading_date': {
                                    '$gte': meter_reset_date,  # Only readings after reset
                                    '$gte': billing_period_start,
                                    '$lt': billing_period_end
                                }
                            }).sort('reading_date', -1).limit(1))
                        else:
                            readings = list(db.readings.find({
                                'meter_id': meter['_id'],
                                'reading_date': {'$gte': billing_period_start, '$lt': billing_period_end}
                            }).sort('reading_date', -1).limit(1))

                        if readings:
                            reading = readings[0]
                            consumption = reading['consumption']

                            if consumption <= 0:
                                continue

                            rate_doc = db.rates.find_one({
                                'owner_admin_id': admin_id,
                                'utility_type': meter['meter_type']
                            })
                            rate = rate_doc['rate_per_unit'] if rate_doc else 50.0

                            amount = consumption * rate
                            meter_type = meter['meter_type']

                            # Group by utility type
                            if meter_type not in utilities_by_type:
                                utilities_by_type[meter_type] = {
                                    'line_items': [],
                                    'subtotal': 0.0
                                }

                            utilities_by_type[meter_type]['line_items'].append({
                                'description': f"{meter_type.title()} - {meter['meter_number']}",
                                'consumption': consumption,
                                'rate': rate,
                                'amount': amount,
                                'type': 'utility'
                            })
                            utilities_by_type[meter_type]['subtotal'] += amount

                    # Get payment deadline settings
                    payment_settings = db.payment_settings.find_one({'owner_admin_id': admin_id})
                    
                    # Rent deadline: Always 30 days
                    rent_due_date = datetime.utcnow() + timedelta(days=30)
                    
                    # Utility deadline: Use custom settings or default to immediate (0 days)
                    if payment_settings:
                        util_deadline_days = payment_settings.get('utility_deadline_days', 0)
                        util_deadline_hours = payment_settings.get('utility_deadline_hours', 0)
                        util_deadline_minutes = payment_settings.get('utility_deadline_minutes', 0)
                    else:
                        util_deadline_days = 0
                        util_deadline_hours = 0
                        util_deadline_minutes = 0
                    
                    utility_due_date = datetime.utcnow() + timedelta(
                        days=util_deadline_days,
                        hours=util_deadline_hours,
                        minutes=util_deadline_minutes
                    )

                    # Generate RENT invoice if rent exists AND invoice_type includes rent
                    if rent_line_items and invoice_type_filter in ['both', 'rent']:
                        invoice_number = f"INV-{current_month}-R-{counter:05d}"
                        counter += 1

                        rent_total = rent_subtotal
                        
                        # Apply credit balance to rent first
                        credit_balance = tenant.get('credit_balance', 0)
                        rent_credit_used = 0
                        rent_balance_due = rent_total
                        rent_status = 'pending'
                        
                        if credit_balance > 0:
                            if credit_balance >= rent_total:
                                rent_balance_due = 0
                                rent_credit_used = rent_total
                                rent_status = 'paid'
                                credit_balance -= rent_credit_used
                            else:
                                rent_balance_due = rent_total - credit_balance
                                rent_credit_used = credit_balance
                                rent_status = 'partial'
                                credit_balance = 0

                            if rent_credit_used > 0:
                                db.users.update_one(
                                    {'_id': tenant_id},
                                    {'$inc': {'credit_balance': -rent_credit_used}}
                                )

                        invoice_data = {
                            'owner_admin_id': admin_id,
                            'tenant_id': tenant_id,
                            'property_id': tenant.get('property_id'),
                            'invoice_number': invoice_number,
                            'invoice_type': 'rent',
                            'invoice_date': datetime.utcnow(),
                            'due_date': rent_due_date,
                            'billing_period_start': billing_period_start,
                            'billing_period_end': billing_period_end,
                            'line_items': rent_line_items,
                            'subtotal': rent_subtotal,
                            'tax_amount': 0.0,
                            'total_amount': rent_total,
                            'credit_applied': rent_credit_used,
                            'balance': rent_balance_due,
                            'status': rent_status,
                            'created_at': datetime.utcnow()
                        }

                        db.invoices.insert_one(invoice_data)
                        generated += 1

                        try:
                            send_invoice_notification(
                                tenant['email'],
                                tenant['full_name'],
                                invoice_number,
                                f"{rent_balance_due:.2f}",
                                rent_due_date.strftime('%B %d, %Y')
                            )
                        except Exception as e:
                            logger.error(f"Email notification failed: {e}")

                    # Generate UTILITY invoices - one per utility type
                    if utilities_by_type and invoice_type_filter in ['both', 'utility']:
                        for utility_type, utility_data in utilities_by_type.items():
                            invoice_number = f"INV-{current_month}-{utility_type[0].upper()}-{counter:05d}"
                            counter += 1

                            utility_line_items = utility_data['line_items']
                            utility_subtotal = utility_data['subtotal']
                            utility_total = utility_subtotal
                            
                            # Apply remaining credit balance to this utility
                            utility_credit_used = 0
                            utility_balance_due = utility_total
                            utility_status = 'pending'
                            
                            if credit_balance > 0:
                                if credit_balance >= utility_total:
                                    utility_balance_due = 0
                                    utility_credit_used = utility_total
                                    utility_status = 'paid'
                                    credit_balance -= utility_credit_used
                                else:
                                    utility_balance_due = utility_total - credit_balance
                                    utility_credit_used = credit_balance
                                    utility_status = 'partial'
                                    credit_balance = 0

                                if utility_credit_used > 0:
                                    db.users.update_one(
                                        {'_id': tenant_id},
                                        {'$inc': {'credit_balance': -utility_credit_used}}
                                    )

                            invoice_data = {
                                'owner_admin_id': admin_id,
                                'tenant_id': tenant_id,
                                'property_id': tenant.get('property_id'),
                                'invoice_number': invoice_number,
                                'invoice_type': 'utility',
                                'utility_type': utility_type,
                                'invoice_date': datetime.utcnow(),
                                'due_date': utility_due_date,
                                'billing_period_start': billing_period_start,
                                'billing_period_end': billing_period_end,
                                'line_items': utility_line_items,
                                'subtotal': utility_subtotal,
                                'tax_amount': 0.0,
                                'total_amount': utility_total,
                                'credit_applied': utility_credit_used,
                                'balance': utility_balance_due,
                                'status': utility_status,
                                'created_at': datetime.utcnow()
                            }

                            db.invoices.insert_one(invoice_data)
                            generated += 1

                            try:
                                send_invoice_notification(
                                    tenant['email'],
                                    tenant['full_name'],
                                    invoice_number,
                                    f"{utility_balance_due:.2f}",
                                    utility_due_date.strftime('%B %d, %Y')
                                )
                            except Exception as e:
                                logger.error(f"Email notification failed: {e}")

                    # Skip if neither rent nor utilities
                    if not rent_line_items and not utilities_by_type:
                        skipped += 1

                except Exception as e:
                    logger.error(f"Error generating invoice: {e}")
                    skipped += 1

            if generated > 0:
                flash(f'{generated} invoice(s) generated successfully!', 'success')
            if skipped > 0:
                flash(f'{skipped} tenant(s) skipped', 'warning')

            return redirect(url_for('invoices'))

        except Exception as e:
            logger.error(f"Error in selective invoices: {e}")
            flash(f'Error generating invoices: {str(e)}', 'danger')
            return redirect(url_for('selective_invoices'))

    # GET request - show selection page with updated logic
    tenants = list(db.users.find({
        'owner_admin_id': admin_id,
        'role': 'tenant',
        'is_active': True
    }))

    current_date = datetime.utcnow()
    billing_period_start = datetime(current_date.year, current_date.month, 1)

    for tenant in tenants:
        if tenant.get('property_id'):
            property_info = db.properties.find_one({'_id': tenant['property_id']})
            tenant['property_name'] = property_info['property_name'] if property_info else 'N/A'

        tenant['meters_count'] = db.meters.count_documents({'tenant_id': tenant['_id']})

        # REMOVED: Check for unpaid invoices globally
        # Previously this prevented generating utilities if rent was unpaid (and vice versa)
        # Now each invoice type can be generated independently:
        # - Tenant can pay utilities without paying rent
        # - Tenant can pay rent without paying utilities
        # The only check is: no duplicate invoice for the SAME MONTH/TYPE (handled in generate functions)
        tenant['has_pending_invoice'] = False  # Legacy field - always False now

        # Check for recent readings AFTER meter reset
        meters = list(db.meters.find({'tenant_id': tenant['_id']}))
        has_valid_readings = False

        for meter in meters:
            meter_reset_date = meter.get('reset_date')

            if meter_reset_date:
                # Check for readings after reset
                readings = db.readings.find_one({
                    'meter_id': meter['_id'],
                    'reading_date': {'$gte': meter_reset_date}
                })
            else:
                # No reset, check for any recent readings
                readings = db.readings.find_one({
                    'meter_id': meter['_id'],
                    'reading_date': {'$gte': billing_period_start}
                })

            if readings and readings.get('consumption', 0) > 0:
                has_valid_readings = True
                break

        # Also check if tenant has rent (even without readings, they should be invoiced)
        has_rent = tenant.get('rent_amount', 0) > 0
        tenant['has_readings'] = has_valid_readings or has_rent

    return render_template('admin/selective_invoices.html', tenants=tenants)


# ============================================
# INVOICE PREVIEW & GENERATION HELPERS
# ============================================
@app.route('/api/invoice-preview', methods=['POST'])
@admin_required
def invoice_preview():
    """Preview invoices before generation - shows what WILL be generated"""
    try:
        admin_id = ObjectId(session.get('user_id'))
        data = request.get_json()
        tenant_ids = data.get('tenant_ids', [])

        if not tenant_ids:
            return jsonify({'success': False, 'error': 'No tenants selected'}), 400

        previews = []
        current_month = datetime.utcnow().strftime('%Y%m')
        current_date = datetime.utcnow()
        billing_period_start = datetime(current_date.year, current_date.month, 1)

        if current_date.month == 12:
            billing_period_end = datetime(current_date.year + 1, 1, 1)
        else:
            billing_period_end = datetime(current_date.year, current_date.month + 1, 1)

        for tenant_id_str in tenant_ids:
            try:
                tenant_id = ObjectId(tenant_id_str)
                tenant = db.users.find_one({'_id': tenant_id, 'owner_admin_id': admin_id})

                if not tenant:
                    continue

                meters = list(db.meters.find({'tenant_id': tenant_id}))

                if not meters:
                    previews.append({
                        'tenant_id': str(tenant_id),
                        'tenant_name': tenant.get('full_name', 'Unknown'),
                        'status': 'skipped',
                        'reason': 'No meters assigned'
                    })
                    continue

                rent_line_items = []
                utility_line_items = []
                rent_subtotal = 0.0
                utility_subtotal = 0.0

                # Add rent
                rent_amount = float(tenant.get('rent_amount', 0))
                if rent_amount > 0:
                    rent_line_items.append({
                        'description': f"Monthly Rent - Unit {tenant.get('unit_number', 'N/A')}",
                        'consumption': 1,
                        'rate': rent_amount,
                        'amount': rent_amount,
                        'type': 'rent'
                    })
                    rent_subtotal += rent_amount

                # Add utilities
                for meter in meters:
                    meter_reset_date = meter.get('reset_date')

                    if meter_reset_date:
                        readings = list(db.readings.find({
                            'meter_id': meter['_id'],
                            'reading_date': {
                                '$gte': meter_reset_date,
                                '$gte': billing_period_start,
                                '$lt': billing_period_end
                            }
                        }).sort('reading_date', -1).limit(1))
                    else:
                        readings = list(db.readings.find({
                            'meter_id': meter['_id'],
                            'reading_date': {'$gte': billing_period_start, '$lt': billing_period_end}
                        }).sort('reading_date', -1).limit(1))

                    if readings:
                        reading = readings[0]
                        consumption = float(reading.get('consumption', 0))

                        if consumption > 0:
                            rate_doc = db.rates.find_one({
                                'owner_admin_id': admin_id,
                                'utility_type': meter['meter_type']
                            })
                            rate = float(rate_doc['rate_per_unit']) if rate_doc else 50.0
                            amount = consumption * rate

                            utility_line_items.append({
                                'description': f"{meter['meter_type'].title()} - {meter['meter_number']}",
                                'consumption': consumption,
                                'rate': rate,
                                'amount': amount,
                                'type': 'utility'
                            })
                            utility_subtotal += amount

                if not rent_line_items and not utility_line_items:
                    previews.append({
                        'tenant_id': str(tenant_id),
                        'tenant_name': tenant.get('full_name', 'Unknown'),
                        'status': 'skipped',
                        'reason': 'No rent or consumption data'
                    })
                    continue

                # Get payment settings
                payment_settings = db.payment_settings.find_one({'owner_admin_id': admin_id})
                
                # Rent deadline is always 30 days
                rent_deadline_days = 30
                rent_deadline_hours = 0
                rent_deadline_minutes = 0

                # Utility deadline is configurable
                if payment_settings:
                    utility_deadline_days = payment_settings.get('utility_deadline_days', payment_settings.get('deadline_days', 15))
                    utility_deadline_hours = payment_settings.get('utility_deadline_hours', 0)
                    utility_deadline_minutes = payment_settings.get('utility_deadline_minutes', 0)
                else:
                    utility_deadline_days = 15
                    utility_deadline_hours = 0
                    utility_deadline_minutes = 0

                credit_balance = float(tenant.get('credit_balance', 0))

                # Generate rent invoice preview if rent exists
                if rent_line_items:
                    rent_total = rent_subtotal
                    rent_balance_due = rent_total

                    if credit_balance > 0:
                        if credit_balance >= rent_total:
                            rent_balance_due = 0.0
                            credit_balance -= rent_total
                        else:
                            rent_balance_due = rent_total - credit_balance
                            credit_balance = 0.0

                    previews.append({
                        'tenant_id': str(tenant_id),
                        'tenant_name': tenant.get('full_name', 'Unknown'),
                        'tenant_email': tenant.get('email', 'N/A'),
                        'unit': tenant.get('unit_number', 'N/A'),
                        'invoice_type': 'rent',
                        'status': 'ready',
                        'line_items': rent_line_items,
                        'subtotal': round(rent_subtotal, 2),
                        'total_amount': round(rent_total, 2),
                        'credit_balance': round(float(tenant.get('credit_balance', 0)), 2),
                        'balance_due': round(rent_balance_due, 2),
                        'deadline_days': rent_deadline_days,
                        'deadline_hours': rent_deadline_hours,
                        'deadline_minutes': rent_deadline_minutes
                    })

                # Generate utility invoice preview if utilities exist
                if utility_line_items:
                    utility_total = utility_subtotal
                    utility_balance_due = utility_total

                    if credit_balance > 0:
                        if credit_balance >= utility_total:
                            utility_balance_due = 0.0
                        else:
                            utility_balance_due = utility_total - credit_balance

                    previews.append({
                        'tenant_id': str(tenant_id),
                        'tenant_name': tenant.get('full_name', 'Unknown'),
                        'tenant_email': tenant.get('email', 'N/A'),
                        'unit': tenant.get('unit_number', 'N/A'),
                        'invoice_type': 'utility',
                        'status': 'ready',
                        'line_items': utility_line_items,
                        'subtotal': round(utility_subtotal, 2),
                        'total_amount': round(utility_total, 2),
                        'credit_balance': round(credit_balance, 2),
                        'balance_due': round(utility_balance_due, 2),
                        'deadline_days': utility_deadline_days,
                        'deadline_hours': utility_deadline_hours,
                        'deadline_minutes': utility_deadline_minutes
                    })

            except Exception as e:
                logger.error(f"Error previewing invoice for tenant: {e}")

        # Summary stats
        ready_count = len([p for p in previews if p['status'] == 'ready'])
        skipped_count = len([p for p in previews if p['status'] == 'skipped'])

        return jsonify({
            'success': True,
            'preview_count': len(previews),
            'ready_count': ready_count,
            'skipped_count': skipped_count,
            'previews': previews
        })

    except Exception as e:
        logger.error(f"Invoice preview error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/admin/invoice/<invoice_id>')
@admin_required
def invoice_detail(invoice_id):
    """View invoice details"""
    from datetime import datetime
    admin_id = ObjectId(session.get('user_id'))
    invoice = db.invoices.find_one({'_id': ObjectId(invoice_id), 'owner_admin_id': admin_id})

    if not invoice:
        flash('Invoice not found', 'danger')
        return redirect(url_for('invoices'))

    tenant = db.users.find_one({'_id': invoice['tenant_id']})
    property_data = None
    if invoice.get('property_id'):
        property_data = db.properties.find_one({'_id': invoice['property_id']})

    payments = list(db.payments.find({'invoice_id': ObjectId(invoice_id)}).sort('created_at', -1))

    return render_template('admin/invoice_detail.html', invoice=invoice, tenant=tenant, property=property_data,
                           payments=payments, now=datetime.now())


@app.route('/admin/invoice/<invoice_id>/export')
@admin_required
def export_invoice_pdf(invoice_id):
    """Export invoice as PDF"""
    try:
        admin_id = ObjectId(session.get('user_id'))
        invoice = db.invoices.find_one({'_id': ObjectId(invoice_id), 'owner_admin_id': admin_id})

        if not invoice:
            flash('Invoice not found', 'danger')
            return redirect(url_for('invoices'))

        tenant = db.users.find_one({'_id': invoice['tenant_id']})
        property_data = None
        if invoice.get('property_id'):
            property_data = db.properties.find_one({'_id': invoice['property_id']})

        filename = f"{invoice['invoice_number']}.pdf"
        filepath = os.path.join(app.config['EXPORT_FOLDER'], filename)

        generate_invoice_pdf(invoice, tenant, property_data, filepath)

        return send_file(
            filepath,
            as_attachment=True,
            download_name=filename,
            mimetype='application/pdf'
        )
    except Exception as e:
        logger.error(f'Error generating PDF: {str(e)}')
        flash(f'Error generating PDF: {str(e)}', 'danger')
        return redirect(url_for('invoices'))


# PAYMENTS
@app.route('/admin/payments')
@admin_required
def payments():
    """View all payments"""
    admin_id = ObjectId(session.get('user_id'))
    all_payments = list(db.payments.find({'owner_admin_id': admin_id}).sort('created_at', -1))

    for payment in all_payments:
        tenant = db.users.find_one({'_id': payment['tenant_id']})
        payment['tenant_name'] = tenant['full_name'] if tenant else 'Unknown'

        invoice = db.invoices.find_one({'_id': payment['invoice_id']})
        payment['invoice_number'] = invoice['invoice_number'] if invoice else 'N/A'

    return render_template('admin/payments.html', payments=all_payments)


@app.route('/admin/payments/verify/<payment_id>', methods=['POST'])
@admin_required
def verify_payment(payment_id):
    """Verify a payment - FIXED VERSION"""
    admin_id = ObjectId(session.get('user_id'))

    # Manual rate limiting check (inline to avoid decorator issues)
    try:
        ip = request.remote_addr or 'unknown'
        key = f"rl:{ip}:verify_payment"
        now = time.time()
        window = rate_limits.get(key, [])
        window = [t for t in window if t > now - 60]  # 60 second window
        if len(window) >= 20:  # max 20 calls
            flash('Too many verification attempts. Please wait a moment.', 'warning')
            return redirect(url_for('payments'))
        window.append(now)
        rate_limits[key] = window
    except Exception:
        pass  # Continue even if rate limiting fails

    try:
        payment_obj_id = ObjectId(payment_id)
    except:
        flash('Invalid payment ID', 'danger')
        return redirect(url_for('payments'))

    # Atomically mark payment as verified
    payment = db.payments.find_one_and_update(
        {'_id': payment_obj_id, 'owner_admin_id': admin_id, 'status': {'$ne': 'verified'}},
        {'$set': {'status': 'verified', 'verified_at': datetime.utcnow()}},
        return_document=ReturnDocument.BEFORE
    )

    if not payment:
        flash('Payment not found or already verified', 'danger')
        return redirect(url_for('payments'))

    invoice_id = payment.get('invoice_id')
    payment_amount = float(payment.get('amount', 0))
    tenant_id = payment.get('tenant_id')

    # Get current invoice to check balance
    invoice = db.invoices.find_one({'_id': invoice_id, 'owner_admin_id': admin_id})

    if not invoice:
        flash('Invoice not found', 'danger')
        return redirect(url_for('payments'))

    current_balance = float(invoice.get('balance', 0))
    new_balance = current_balance - payment_amount
    credit_amount = 0.0

    # Determine new status based on remaining balance
    if new_balance <= 0:
        # Fully paid or overpaid
        if new_balance < 0:
            credit_amount = abs(new_balance)
            # Credit tenant account
            db.users.update_one(
                {'_id': tenant_id},
                {'$inc': {'credit_balance': credit_amount}}
            )
            # Record overpayment in payment document
            db.payments.update_one(
                {'_id': payment_obj_id},
                {'$set': {'overpayment_amount': credit_amount}}
            )
        new_balance = 0.0
        new_status = 'paid'
    else:
        # Partial payment - balance still remaining
        new_status = 'partial'

    # Update invoice with new balance and status
    db.invoices.update_one(
        {'_id': invoice_id},
        {'$set': {
            'balance': new_balance,
            'status': new_status,
            'last_payment_date': datetime.utcnow()
        }}
    )

    # Auto-reset meters ONLY if invoice is marked as paid and type is utility
    if new_status == 'paid' and invoice.get('invoice_type') == 'utility':
        # Get all meters for this tenant in one query
        meters = list(db.meters.find({
            'tenant_id': tenant_id,
            'owner_admin_id': admin_id,
            'last_reading': {'$gt': 0}
        }, {'_id': 1, 'meter_number': 1, 'last_reading': 1}))

        if meters:
            # Batch insert meter resets
            reset_records = [{
                'owner_admin_id': admin_id,
                'meter_id': meter['_id'],
                'meter_number': meter['meter_number'],
                'old_reading': meter['last_reading'],
                'reset_date': datetime.utcnow(),
                'reset_by': 'System (Auto-reset after utility payment)',
                'tenant_id': tenant_id,
                'reason': f'Automatic reset after utility invoice {invoice["invoice_number"]} payment',
                'payment_id': payment_obj_id
            } for meter in meters]

            if reset_records:
                db.meter_resets.insert_many(reset_records)
                # Batch reset all meters
                db.meters.update_many(
                    {'_id': {'$in': [m['_id'] for m in meters]}},
                    {'$set': {'last_reading': 0, 'reset_date': datetime.utcnow()}}
                )
            logger.info(f"Auto-reset {len(meters)} meters for tenant after utility payment")

    # Send payment confirmation email
    tenant = db.users.find_one({'_id': tenant_id, 'owner_admin_id': admin_id})
    if tenant:
        try:
            send_payment_confirmation(
                tenant.get('email'), 
                tenant.get('full_name'), 
                invoice.get('invoice_number', 'N/A'), 
                payment_amount, 
                'verified'
            )
        except Exception as e:
            logger.error(f"Email notification failed: {e}")

    # Log audit trail
    log_audit(admin_id, 'payment_verified', 'payments', 'success', 
              {'payment_id': str(payment_obj_id), 'amount': payment_amount, 'invoice_id': str(invoice_id)})

    # Show appropriate flash message
    if credit_amount > 0:
        flash(f'Payment verified! Overpayment of KES {credit_amount:.2f} credited to tenant account.', 'success')
    elif new_status == 'paid':
        flash('Payment verified! Invoice fully paid.', 'success')
    else:
        flash(f'Payment verified! Remaining balance: KES {new_balance:.2f}', 'success')

    return redirect(url_for('payments'))



@app.route('/admin/payment/<payment_id>/receipt')
@admin_required
def view_payment_receipt(payment_id):
    """View payment receipt - FIXED to allow viewing"""
    admin_id = ObjectId(session.get('user_id'))
    payment = db.payments.find_one({'_id': ObjectId(payment_id), 'owner_admin_id': admin_id})

    if payment and payment.get('receipt_filename'):
        filepath = os.path.join(app.config['UPLOAD_FOLDER'], payment['receipt_filename'])
        if os.path.exists(filepath):
            return send_file(filepath)

    flash('Receipt not found', 'danger')
    return redirect(url_for('payments'))


# PAYMENT SETTINGS
@app.route('/admin/payment-settings', methods=['GET', 'POST'])
@admin_required
def payment_settings():
    """Manage payment methods"""
    admin_id = ObjectId(session.get('user_id'))

    if request.method == 'POST':
        method_id = request.form.get('method_id')
        is_enabled = request.form.get('is_enabled') == 'true'
        prompt_message = request.form.get('prompt_message', '').strip()
        instructions = request.form.get('instructions', '').strip()

        update_data = {
            'is_enabled': is_enabled,
            'prompt_message': prompt_message,
            'instructions': instructions
        }

        db.payment_methods.update_one(
            {'_id': ObjectId(method_id), 'owner_admin_id': admin_id},
            {'$set': update_data}
        )

        flash('Payment method updated successfully!', 'success')
        return redirect(url_for('payment_settings'))

    ensure_payment_methods(admin_id)
    payment_methods = list(db.payment_methods.find({'owner_admin_id': admin_id}))

    return render_template('admin/payment_settings.html', payment_methods=payment_methods)


# NOTICES
@app.route('/admin/notices')
@admin_required
def notices():
    """View all notices"""
    admin_id = ObjectId(session.get('user_id'))
    notices = list(db.notices.find({'owner_admin_id': admin_id}).sort('created_at', -1))

    # Enrich with recipient count
    for notice in notices:
        if notice.get('recipient_type') == 'all':
            notice['recipient_count'] = db.users.count_documents({
                'owner_admin_id': admin_id,
                'role': 'tenant',
                'is_active': True
            })
        elif notice.get('recipient_type') == 'selected':
            notice['recipient_count'] = len(notice.get('recipient_ids', []))
        elif notice.get('recipient_type') == 'property':
            notice['recipient_count'] = db.users.count_documents({
                'owner_admin_id': admin_id,
                'role': 'tenant',
                'property_id': notice.get('property_id'),
                'is_active': True
            })

    return render_template('admin/notices.html', notices=notices)


@app.route('/admin/notices/new', methods=['GET', 'POST'])
@admin_required
def create_notice():
    """Create and send a new notice - FIXED VERSION"""
    admin_id = ObjectId(session.get('user_id'))

    if request.method == 'POST':
        try:
            title = request.form.get('title', '').strip()
            message = request.form.get('message', '').strip()
            priority = request.form.get('priority', 'normal')
            recipient_type = request.form.get('recipient_type', 'all')
            send_email = request.form.get('send_email') == 'true'

            if not title or not message:
                flash('Please provide both title and message', 'warning')
                return redirect(url_for('create_notice'))

            notice_data = {
                'owner_admin_id': admin_id,
                'title': title,
                'message': message,
                'priority': priority,
                'recipient_type': recipient_type,
                'send_email': send_email,
                'created_at': datetime.utcnow(),
                'created_by': session.get('full_name')
            }

            # Determine recipients
            recipients = []

            if recipient_type == 'all':
                recipients = list(db.users.find({
                    'owner_admin_id': admin_id,
                    'role': 'tenant',
                    'is_active': True
                }))

            elif recipient_type == 'selected':
                selected_ids = request.form.getlist('tenant_ids')
                if not selected_ids:
                    flash('Please select at least one tenant', 'warning')
                    return redirect(url_for('create_notice'))

                recipient_ids = [ObjectId(tid) for tid in selected_ids]
                recipients = list(db.users.find({
                    '_id': {'$in': recipient_ids},
                    'owner_admin_id': admin_id,
                    'role': 'tenant'
                }))
                notice_data['recipient_ids'] = recipient_ids

            elif recipient_type == 'property':
                property_id = request.form.get('property_id')
                if not property_id:
                    flash('Please select a property', 'warning')
                    return redirect(url_for('create_notice'))

                property_id = ObjectId(property_id)
                recipients = list(db.users.find({
                    'owner_admin_id': admin_id,
                    'role': 'tenant',
                    'property_id': property_id,
                    'is_active': True
                }))
                notice_data['property_id'] = property_id

            if not recipients:
                flash('No recipients found for the selected criteria', 'warning')
                return redirect(url_for('create_notice'))

            # Save notice
            result = db.notices.insert_one(notice_data)
            notice_id = result.inserted_id

            # Create notifications
            notifications_created = 0
            emails_sent = 0

            for recipient in recipients:
                # Create in-app notification
                db.notifications.insert_one({
                    'owner_admin_id': admin_id,
                    'user_id': recipient['_id'],
                    'notice_id': notice_id,
                    'title': title,
                    'message': message,
                    'priority': priority,
                    'is_read': False,
                    'created_at': datetime.utcnow()
                })
                notifications_created += 1

                # Send email if requested
                if send_email:
                    try:
                        send_notice_email(
                            recipient['email'],
                            recipient['full_name'],
                            title,
                            message,
                            priority
                        )
                        emails_sent += 1
                    except Exception as e:
                        logger.error(f"Failed to send notice email to {recipient['email']}: {e}")

            flash(f'Notice sent to {notifications_created} tenant(s)!', 'success')
            if send_email:
                flash(f'{emails_sent} email notification(s) sent', 'info')

            return redirect(url_for('notices'))

        except Exception as e:
            logger.error(f"Error creating notice: {e}")
            flash(f'Error creating notice: {str(e)}', 'danger')
            return redirect(url_for('create_notice'))

    # GET request - show form
    tenants = list(db.users.find({
        'owner_admin_id': admin_id,
        'role': 'tenant',
        'is_active': True
    }))

    properties = list(db.properties.find({'owner_admin_id': admin_id}))

    # Enrich tenant data
    for tenant in tenants:
        if tenant.get('property_id'):
            property_info = db.properties.find_one({'_id': tenant['property_id']})
            tenant['property_name'] = property_info['property_name'] if property_info else 'N/A'

    return render_template('admin/create_notice.html', tenants=tenants, properties=properties)

@app.route('/admin/notices/<notice_id>/delete', methods=['POST'])
@admin_required
def delete_notice(notice_id):
    """Delete a notice"""
    admin_id = ObjectId(session.get('user_id'))

    db.notices.delete_one({'_id': ObjectId(notice_id), 'owner_admin_id': admin_id})
    db.notifications.delete_many({'notice_id': ObjectId(notice_id)})

    flash('Notice deleted successfully', 'success')
    return redirect(url_for('notices'))


# TENANT ROUTES

@app.route('/tenant/dashboard')
@tenant_required
def tenant_dashboard():
    """Tenant dashboard with stats and recent activity"""
    try:
        tenant_id = ObjectId(session.get('user_id'))
        tenant = db.users.find_one({'_id': tenant_id})

        if not tenant:
            flash('Tenant account not found', 'danger')
            return redirect(url_for('login'))

        property_info = None
        if tenant.get('property_id'):
            property_info = db.properties.find_one({'_id': tenant['property_id']})

        meters = list(db.meters.find({'tenant_id': tenant_id}))
        invoices = list(db.invoices.find({'tenant_id': tenant_id}).sort('invoice_date', -1).limit(5))

        pending_invoices_count = db.invoices.count_documents({
            'tenant_id': tenant_id,
            'status': {'$in': ['pending', 'partial']}
        })

        pending_amount = sum(
            inv.get('balance', 0) for inv in invoices
            if inv.get('status') in ['pending', 'partial']
        )

        credit_balance = tenant.get('credit_balance', 0)
        rent_amount = tenant.get('rent_amount', 0)

        unread_notices_count = db.notifications.count_documents({
            'user_id': tenant_id,
            'is_read': False
        })

        stats = {
            'meters': len(meters),
            'pending_invoices': pending_invoices_count,
            'pending_amount': pending_amount,
            'credit_balance': credit_balance,
            'unread_notices': unread_notices_count,
            'rent_amount': rent_amount
        }

        return render_template(
            'tenant/dashboard.html',
            stats=stats,
            meters=meters,
            invoices=invoices,
            property=property_info,
            tenant=tenant,
            unread_notices_count=unread_notices_count,
            now=datetime.utcnow()
        )

    except Exception as e:
        logger.error(f"Error loading tenant dashboard: {e}")
        flash('Error loading dashboard', 'danger')
        return redirect(url_for('login'))


@app.route('/tenant/invoices')
@tenant_required
def tenant_invoices():
    """View all tenant invoices"""
    try:
        tenant_id = ObjectId(session.get('user_id'))
        invoices = list(db.invoices.find({'tenant_id': tenant_id}).sort('invoice_date', -1))
        return render_template('tenant/invoices.html', invoices=invoices, now=datetime.utcnow())
    except Exception as e:
        logger.error(f"Error loading invoices: {e}")
        flash('Error loading invoices', 'danger')
        return redirect(url_for('tenant_dashboard'))


@app.route('/tenant/invoice/<invoice_id>')
@tenant_required
def view_invoice(invoice_id):
    """View single invoice details"""
    try:
        tenant_id = ObjectId(session.get('user_id'))
        invoice = db.invoices.find_one({'_id': ObjectId(invoice_id), 'tenant_id': tenant_id})

        if not invoice:
            flash('Invoice not found', 'danger')
            return redirect(url_for('tenant_invoices'))

        payments = list(db.payments.find({'invoice_id': ObjectId(invoice_id)}).sort('created_at', -1))

        # Get payment methods for this tenant's admin
        tenant = db.users.find_one({'_id': tenant_id})
        payment_methods = []
        if tenant:
            payment_methods = list(db.payment_methods.find({
                'owner_admin_id': tenant['owner_admin_id'],
                'is_enabled': True
            }))

        return render_template(
            'tenant/invoice_detail.html',
            invoice=invoice,
            payments=payments,
            payment_methods=payment_methods,
            now=datetime.utcnow()
        )
    except Exception as e:
        logger.error(f"Error viewing invoice: {e}")
        flash('Error loading invoice details', 'danger')
        return redirect(url_for('tenant_invoices'))


@app.route('/tenant/invoice/<invoice_id>/pay', methods=['POST'])
@tenant_required
def pay_invoice(invoice_id):
    """Process invoice payment - FIXED VERSION"""
    try:
        tenant_id = ObjectId(session.get('user_id'))
        invoice = db.invoices.find_one({'_id': ObjectId(invoice_id), 'tenant_id': tenant_id})

        if not invoice:
            return jsonify({'success': False, 'message': 'Invoice not found'}), 404

        # Check if invoice is already paid
        if invoice.get('status') == 'paid':
            return jsonify({'success': False, 'message': 'Invoice is already paid'}), 400

        amount = float(request.form.get('amount', 0))
        payment_method = request.form.get('payment_method', '')

        if amount <= 0:
            return jsonify({'success': False, 'message': 'Amount must be greater than zero'}), 400

        # Verify payment method is enabled
        method_config = db.payment_methods.find_one({
            'owner_admin_id': invoice['owner_admin_id'],
            'method_type': payment_method,
            'is_enabled': True
        })

        if not method_config:
            return jsonify({'success': False, 'message': 'Invalid or disabled payment method'}), 400

        payment_data = {
            'owner_admin_id': invoice['owner_admin_id'],
            'tenant_id': tenant_id,
            'invoice_id': ObjectId(invoice_id),
            'amount': amount,
            'payment_method': payment_method,
            'payment_method_name': method_config['method_name'],
            'status': 'pending',
            'created_at': datetime.utcnow(),
            'updated_at': datetime.utcnow()
        }

        # Handle file upload
        if 'receipt_file' in request.files:
            file = request.files['receipt_file']
            if file and file.filename and allowed_file(file.filename):
                filename = secure_filename(file.filename)
                timestamp = datetime.utcnow().strftime('%Y%m%d%H%M%S')
                receipt_filename = f"{tenant_id}_{timestamp}_{filename}"
                filepath = os.path.join(app.config['UPLOAD_FOLDER'], receipt_filename)
                file.save(filepath)
                payment_data['receipt_filename'] = receipt_filename

        # Handle payment method specific fields
        if payment_method == 'mpesa':
            payment_data['phone_number'] = request.form.get('phone_number', '')
            payment_data['mpesa_transaction_code'] = request.form.get('mpesa_transaction_code', '')
        elif payment_method == 'bank_transfer':
            payment_data['bank_name'] = request.form.get('bank_name', '')
            payment_data['bank_reference'] = request.form.get('bank_reference', '')
            payment_data['bank_transfer_date'] = request.form.get('bank_transfer_date', '')
        elif payment_method == 'cheque':
            payment_data['cheque_number'] = request.form.get('cheque_number', '')
            payment_data['cheque_bank'] = request.form.get('cheque_bank', '')
            payment_data['cheque_date'] = request.form.get('cheque_date', '')
        elif payment_method == 'cash':
            payment_data['cash_receipt_number'] = request.form.get('cash_receipt_number', '')
            payment_data['cash_payment_date'] = request.form.get('cash_payment_date', '')

        payment_notes = request.form.get('payment_notes', '').strip()
        if payment_notes:
            payment_data['payment_notes'] = payment_notes

        db.payments.insert_one(payment_data)

        overpayment_msg = ""
        if amount > invoice.get('balance', 0):
            credit_amount = amount - invoice['balance']
            overpayment_msg = f" Overpayment of KES {credit_amount:.2f} will be credited after verification."

        return jsonify({
            'success': True,
            'message': f'Payment of KES {amount:.2f} submitted successfully!{overpayment_msg}',
            'amount': amount,
            'method': method_config['method_name']
        })

    except Exception as e:
        logger.error(f"Payment error: {e}")
        return jsonify({'success': False, 'message': 'Failed to process payment'}), 500


@app.route('/tenant/invoice/<invoice_id>/download')
@tenant_required
def tenant_download_invoice(invoice_id):
    """Download invoice as PDF"""
    try:
        tenant_id = ObjectId(session.get('user_id'))
        invoice = db.invoices.find_one({'_id': ObjectId(invoice_id), 'tenant_id': tenant_id})

        if not invoice:
            flash('Invoice not found', 'danger')
            return redirect(url_for('tenant_invoices'))

        tenant = db.users.find_one({'_id': tenant_id})
        property_data = None
        if invoice.get('property_id'):
            property_data = db.properties.find_one({'_id': invoice['property_id']})

        filename = f"{invoice['invoice_number']}.pdf"
        filepath = os.path.join(app.config['EXPORT_FOLDER'], filename)
        os.makedirs(app.config['EXPORT_FOLDER'], exist_ok=True)

        generate_invoice_pdf(invoice, tenant, property_data, filepath)

        return send_file(filepath, as_attachment=True, download_name=filename, mimetype='application/pdf')
    except Exception as e:
        logger.error(f'Error downloading invoice: {e}')
        flash('Error generating PDF', 'danger')
        return redirect(url_for('tenant_invoices'))


@app.route('/tenant/credit-balance')
@tenant_required
def view_credit_balance():
    """View tenant credit balance and history"""
    try:
        tenant_id = ObjectId(session.get('user_id'))
        tenant = db.users.find_one({'_id': tenant_id})

        if not tenant:
            flash('Account not found', 'danger')
            return redirect(url_for('login'))

        credit_balance = tenant.get('credit_balance', 0)
        credit_history = []

        # Get invoices with credit applied
        invoices_with_credit = list(db.invoices.find({
            'tenant_id': tenant_id,
            'credit_applied': {'$gt': 0}
        }).sort('invoice_date', -1))

        for invoice in invoices_with_credit:
            credit_history.append({
                'date': invoice.get('invoice_date', datetime.utcnow()),
                'amount': invoice.get('credit_applied', 0),
                'invoice': invoice.get('invoice_number', 'N/A'),
                'type': 'deducted'
            })

        # Get overpayments that created credits
        overpayments = list(db.payments.find({
            'tenant_id': tenant_id,
            'status': 'verified',
            'overpayment_amount': {'$gt': 0}
        }).sort('verified_at', -1))

        for payment in overpayments:
            credit_history.append({
                'date': payment.get('verified_at', payment.get('created_at')),
                'amount': payment.get('overpayment_amount', 0),
                'invoice': payment.get('invoice_number', 'N/A'),
                'type': 'added'
            })

        credit_history.sort(key=lambda x: x['date'], reverse=True)

        return render_template(
            'tenant/credit_balance.html',
            credit_balance=credit_balance,
            credit_history=credit_history,
            tenant=tenant
        )
    except Exception as e:
        logger.error(f"Error viewing credit balance: {e}")
        flash('Error loading credit balance', 'danger')
        return redirect(url_for('tenant_dashboard'))


@app.route('/tenant/meters')
@tenant_required
def tenant_meters():
    """View tenant's meters and readings"""
    try:
        tenant_id = ObjectId(session.get('user_id'))
        meters = list(db.meters.find({'tenant_id': tenant_id}))

        for meter in meters:
            recent_readings = list(db.readings.find({'meter_id': meter['_id']}).sort('reading_date', -1).limit(5))
            meter['recent_readings'] = recent_readings

        return render_template('tenant/meters.html', meters=meters)
    except Exception as e:
        logger.error(f"Error loading meters: {e}")
        flash('Error loading meters', 'danger')
        return redirect(url_for('tenant_dashboard'))


@app.route('/tenant/payments')
@tenant_required
def tenant_payments():
    """View payment history"""
    try:
        tenant_id = ObjectId(session.get('user_id'))
        payments = list(db.payments.find({'tenant_id': tenant_id}).sort('created_at', -1))

        for payment in payments:
            invoice = db.invoices.find_one({'_id': payment['invoice_id']})
            if invoice:
                payment['invoice_number'] = invoice.get('invoice_number', 'N/A')
                payment['invoice_date'] = invoice.get('invoice_date')
            else:
                payment['invoice_number'] = 'N/A'
                payment['invoice_date'] = None

        return render_template('tenant/payments.html', payments=payments)
    except Exception as e:
        logger.error(f"Error loading payments: {e}")
        flash('Error loading payment history', 'danger')
        return redirect(url_for('tenant_dashboard'))


@app.route('/tenant/profile', methods=['GET', 'POST'])
@tenant_required
def tenant_profile():
    """View and update tenant profile"""
    try:
        tenant_id = ObjectId(session.get('user_id'))
        tenant = db.users.find_one({'_id': tenant_id})

        if not tenant:
            flash('Account not found', 'danger')
            return redirect(url_for('login'))

        if request.method == 'POST':
            full_name = request.form.get('full_name', '').strip()
            phone = request.form.get('phone', '').strip()

            if not full_name or not phone:
                flash('Please fill all required fields', 'warning')
                return render_template('tenant/profile.html', tenant=tenant)

            db.users.update_one({'_id': tenant_id}, {
                '$set': {
                    'full_name': full_name,
                    'phone': phone,
                    'updated_at': datetime.utcnow()
                }
            })

            session['full_name'] = full_name
            flash('Profile updated successfully!', 'success')
            return redirect(url_for('tenant_profile'))

        return render_template('tenant/profile.html', tenant=tenant)
    except Exception as e:
        logger.error(f"Error updating profile: {e}")
        flash('Error updating profile', 'danger')
        return redirect(url_for('tenant_dashboard'))


@app.route('/tenant/change-password', methods=['POST'])
@tenant_required
def change_password():
    """Change tenant password"""
    try:
        tenant_id = ObjectId(session.get('user_id'))
        tenant = db.users.find_one({'_id': tenant_id})

        if not tenant:
            flash('Account not found', 'danger')
            return redirect(url_for('login'))

        current_password = request.form.get('current_password', '')
        new_password = request.form.get('new_password', '')
        confirm_password = request.form.get('confirm_password', '')

        if not check_password_hash(tenant['password'], current_password):
            flash('Current password is incorrect', 'danger')
            return redirect(url_for('tenant_profile'))

        if len(new_password) < 6:
            flash('New password must be at least 6 characters', 'warning')
            return redirect(url_for('tenant_profile'))

        if new_password != confirm_password:
            flash('New passwords do not match', 'danger')
            return redirect(url_for('tenant_profile'))

        db.users.update_one({'_id': tenant_id}, {
            '$set': {
                'password': generate_password_hash(new_password),
                'updated_at': datetime.utcnow()
            }
        })

        flash('Password changed successfully!', 'success')
        return redirect(url_for('tenant_profile'))
    except Exception as e:
        logger.error(f"Error changing password: {e}")
        flash('Error changing password', 'danger')
        return redirect(url_for('tenant_profile'))


@app.route('/tenant/notices')
@tenant_required
def tenant_notices():
    """View tenant's notices"""
    tenant_id = ObjectId(session.get('user_id'))
    notifications = list(db.notifications.find({'user_id': tenant_id}).sort('created_at', -1))
    return render_template('tenant/notices.html', notifications=notifications)


@app.route('/tenant/notices/<notification_id>/read', methods=['POST'])
@tenant_required
def mark_notice_read(notification_id):
    """Mark notice as read"""
    tenant_id = ObjectId(session.get('user_id'))
    db.notifications.update_one(
        {'_id': ObjectId(notification_id), 'user_id': tenant_id},
        {'$set': {'is_read': True, 'read_at': datetime.utcnow()}}
    )
    return jsonify({'success': True})


@app.route('/tenant/notices/unread-count')
@tenant_required
def unread_notices_count():
    """Get count of unread notices"""
    tenant_id = ObjectId(session.get('user_id'))
    count = db.notifications.count_documents({'user_id': tenant_id, 'is_read': False})
    return jsonify({'count': count})


# API ROUTES

@app.route('/api/available-units/<property_id>')
@admin_required
def api_available_units(property_id):
    """Get available units for a property"""
    try:
        admin_id = ObjectId(session.get('user_id'))

        unassigned_meters = list(db.meters.find({
            'property_id': ObjectId(property_id),
            'owner_admin_id': admin_id,
            'is_assigned': False
        }))

        units = {}
        for meter in unassigned_meters:
            unit = meter['unit_number']
            if unit not in units:
                units[unit] = {'unit_number': unit, 'meters': []}
            units[unit]['meters'].append({
                'meter_type': meter['meter_type'],
                'meter_number': meter['meter_number']
            })

        return jsonify({'success': True, 'units': list(units.values())})
    except Exception as e:
        logger.error(f"Error fetching available units: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/payment-methods')
@login_required
def get_payment_methods():
    """Get enabled payment methods for current user's admin"""
    try:
        if session.get('role') == 'tenant':
            tenant = db.users.find_one({'_id': ObjectId(session.get('user_id'))})
            if not tenant:
                return jsonify({'success': False, 'error': 'Tenant not found'}), 404
            admin_id = tenant.get('owner_admin_id')
        else:
            admin_id = ObjectId(session.get('user_id'))

        ensure_payment_methods(admin_id)

        methods = list(db.payment_methods.find({
            'owner_admin_id': admin_id,
            'is_enabled': True
        }).sort('method_type', 1))

        for method in methods:
            method['_id'] = str(method['_id'])
            method['owner_admin_id'] = str(method['owner_admin_id'])
            method.pop('created_at', None)
            method.pop('updated_at', None)

        logger.info(f"Found {len(methods)} enabled payment methods for admin {admin_id}")
        return jsonify({'success': True, 'methods': methods})

    except Exception as e:
        logger.error(f"Error fetching payment methods: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/notices/unread-count')
@tenant_required
def api_unread_notices_count():
    """Get count of unread notices for tenant"""
    try:
        tenant_id = ObjectId(session.get('user_id'))
        count = db.notifications.count_documents({
            'user_id': tenant_id,
            'is_read': False
        })
        return jsonify({'success': True, 'count': count})
    except Exception as e:
        logger.error(f"Error fetching unread count: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/notices/<notification_id>/mark-read', methods=['POST'])
@tenant_required
def api_mark_notice_read(notification_id):
    """Mark a notice as read"""
    try:
        tenant_id = ObjectId(session.get('user_id'))

        result = db.notifications.update_one(
            {'_id': ObjectId(notification_id), 'user_id': tenant_id},
            {'$set': {'is_read': True, 'read_at': datetime.utcnow()}}
        )

        if result.modified_count > 0:
            return jsonify({'success': True, 'message': 'Notice marked as read'})
        else:
            return jsonify({'success': False, 'error': 'Notice not found'}), 404

    except Exception as e:
        logger.error(f"Error marking notice as read: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500



@app.route('/api/mpesa/stk-push', methods=['POST'])
@tenant_required
@rate_limit(10, 60)  # max 10 STK pushes per minute per IP
def initiate_mpesa_payment():
    """Initiate M-Pesa STK Push payment - IMPROVED VERSION"""
    try:
        tenant_id = ObjectId(session.get('user_id'))
        tenant = db.users.find_one({'_id': tenant_id})

        if not tenant:
            logger.error(f"Tenant not found: {tenant_id}")
            return jsonify({'success': False, 'error': 'Tenant not found'}), 404

        # Get and validate request data
        data = request.get_json()
        if not data:
            return jsonify({'success': False, 'error': 'No data provided'}), 400

        invoice_id = data.get('invoice_id')
        amount = data.get('amount')
        phone_number = data.get('phone_number', '').strip()

        # Validate inputs
        if not invoice_id:
            return jsonify({'success': False, 'error': 'Invoice ID is required'}), 400

        try:
            amount = float(amount)
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': 'Invalid amount format'}), 400

        if amount <= 0:
            return jsonify({'success': False, 'error': 'Amount must be greater than zero'}), 400

        if not phone_number:
            return jsonify({'success': False, 'error': 'Phone number is required'}), 400

        # Verify invoice exists and belongs to tenant
        invoice = db.invoices.find_one({
            '_id': ObjectId(invoice_id),
            'tenant_id': tenant_id
        })

        if not invoice:
            logger.error(f"Invoice not found: {invoice_id} for tenant: {tenant_id}")
            return jsonify({'success': False, 'error': 'Invoice not found'}), 404

        # Check if invoice is already paid
        if invoice.get('status') == 'paid':
            return jsonify({'success': False, 'error': 'Invoice is already paid'}), 400

        # Validate amount doesn't exceed invoice balance significantly
        if amount > invoice.get('balance', 0) * 2:
            return jsonify({
                'success': False, 
                'error': f'Amount exceeds invoice balance. Balance: KES {invoice.get("balance", 0):.2f}'
            }), 400

        # Format and validate phone number
        if phone_number.startswith('0'):
            phone_number = '254' + phone_number[1:]
        elif phone_number.startswith('+254'):
            phone_number = phone_number[1:]
        elif phone_number.startswith('254'):
            pass  # Already in correct format
        else:
            return jsonify({'success': False, 'error': 'Invalid phone number format. Use 07XX or 254XXX'}), 400

        # Validate phone number length
        if len(phone_number) != 12:
            return jsonify({'success': False, 'error': 'Invalid phone number length'}), 400

        # Validate phone number contains only digits
        if not phone_number.isdigit():
            return jsonify({'success': False, 'error': 'Phone number must contain only digits'}), 400

        # Check for recent duplicate payment attempts
        recent_payment = db.payments.find_one({
            'tenant_id': tenant_id,
            'invoice_id': ObjectId(invoice_id),
            'phone_number': phone_number,
            'created_at': {'$gte': datetime.utcnow() - timedelta(minutes=2)},
            'status': 'pending'
        })

        if recent_payment:
            return jsonify({
                'success': False,
                'error': 'A payment request was already sent. Please wait for confirmation.'
            }), 429

        # Initialize M-Pesa service
        try:
            mpesa_env = os.getenv('MPESA_ENVIRONMENT', 'sandbox')

            # Validate M-Pesa configuration
            required_env_vars = ['MPESA_CONSUMER_KEY', 'MPESA_CONSUMER_SECRET', 
                               'MPESA_SHORTCODE', 'MPESA_PASSKEY', 'MPESA_CALLBACK_URL']
            missing_vars = [var for var in required_env_vars if not os.getenv(var)]

            if missing_vars:
                logger.error(f"Missing M-Pesa environment variables: {missing_vars}")
                return jsonify({
                    'success': False,
                    'error': 'Payment service is not properly configured. Please contact support.'
                }), 500

            # Force simulation in sandbox
            if mpesa_env == 'sandbox':
                os.environ['MPESA_SIMULATE'] = '1'

            mpesa_service = MPesaService(
                consumer_key=os.getenv('MPESA_CONSUMER_KEY'),
                consumer_secret=os.getenv('MPESA_CONSUMER_SECRET'),
                shortcode=os.getenv('MPESA_SHORTCODE'),
                passkey=os.getenv('MPESA_PASSKEY'),
                environment=mpesa_env
            )

            callback_url = os.getenv('MPESA_CALLBACK_URL')

            logger.info(f"Initiating M-Pesa STK Push: phone={phone_number}, amount={amount}, invoice={invoice['invoice_number']}")

            # Initiate STK Push
            result = mpesa_service.stk_push(
                phone_number=phone_number,
                amount=int(amount),
                account_reference=invoice['invoice_number'],
                transaction_desc=f"Payment for {invoice['invoice_number']}",
                callback_url=callback_url
            )

            logger.info(f"STK Push result: {result}")

        except Exception as mpesa_error:
            logger.error(f"M-Pesa service error: {mpesa_error}", exc_info=True)
            return jsonify({
                'success': False,
                'error': 'Payment service is currently unavailable. Please try again later or use an alternative payment method.'
            }), 503

        # Check if STK Push was successful
        if result.get('success'):
            # Save payment record
            payment_data = {
                'owner_admin_id': invoice['owner_admin_id'],
                'tenant_id': tenant_id,
                'invoice_id': ObjectId(invoice_id),
                'amount': amount,
                'payment_method': 'mpesa',
                'payment_method_name': 'M-Pesa',
                'phone_number': phone_number,
                'mpesa_checkout_request_id': result.get('checkout_request_id'),
                'status': 'pending',
                'created_at': datetime.utcnow(),
                'updated_at': datetime.utcnow(),
                'stk_push_response': result
            }

            payment_result = db.payments.insert_one(payment_data)

            logger.info(f"Payment record created: {payment_result.inserted_id}")

            return jsonify({
                'success': True,
                'message': 'Payment request sent! Please check your phone and enter your M-Pesa PIN.',
                'checkout_request_id': result.get('checkout_request_id'),
                'payment_id': str(payment_result.inserted_id)
            })
        else:
            error_msg = result.get('error', 'Failed to initiate payment')
            logger.error(f"STK Push failed: {error_msg}")
            return jsonify({
                'success': False,
                'error': f'Payment initiation failed: {error_msg}'
            }), 500

    except ValueError as ve:
        logger.error(f"Validation error: {ve}")
        return jsonify({'success': False, 'error': str(ve)}), 400
    except Exception as e:
        logger.error(f"Unexpected error in M-Pesa STK Push: {e}", exc_info=True)
        return jsonify({
            'success': False, 
            'error': 'An unexpected error occurred. Please try again or contact support.'
        }), 500




@app.route('/api/mpesa/callback', methods=['POST'])
def mpesa_callback():
    """Handle M-Pesa payment callback - IMPROVED VERSION"""
    try:
        callback_data = request.get_json()

        if not callback_data:
            logger.error("Empty callback data received")
            return jsonify({'ResultCode': 1, 'ResultDesc': 'Invalid callback data'}), 400

        # Log callback for debugging
        logger.info(f"M-Pesa callback received: {callback_data}")

        # Store raw callback
        db.mpesa_callbacks.insert_one({
            'data': callback_data,
            'created_at': datetime.utcnow(),
            'processed': False
        })

        # Extract callback details
        try:
            stk_callback = callback_data['Body']['stkCallback']
            result_code = stk_callback['ResultCode']
            checkout_request_id = stk_callback['CheckoutRequestID']
            result_desc = stk_callback.get('ResultDesc', 'Unknown')
        except KeyError as e:
            logger.error(f"Invalid callback structure: {e}")
            return jsonify({'ResultCode': 1, 'ResultDesc': 'Invalid callback structure'}), 400

        # Find payment record
        payment = db.payments.find_one({
            'mpesa_checkout_request_id': checkout_request_id
        })

        if not payment:
            logger.warning(f"Payment not found for checkout: {checkout_request_id}")
            return jsonify({'ResultCode': 0, 'ResultDesc': 'Accepted'}), 200

        # Check if payment already processed
        if payment.get('status') in ['verified', 'failed']:
            logger.info(f"Payment already processed: {payment['_id']}")
            return jsonify({'ResultCode': 0, 'ResultDesc': 'Already processed'}), 200

        # Process successful payment
        if result_code == 0:
            try:
                callback_metadata = stk_callback['CallbackMetadata']['Item']
                mpesa_receipt = None
                transaction_date = None
                phone_number = None

                # Extract metadata
                for item in callback_metadata:
                    if item['Name'] == 'MpesaReceiptNumber':
                        mpesa_receipt = item['Value']
                    elif item['Name'] == 'TransactionDate':
                        transaction_date = item['Value']
                    elif item['Name'] == 'PhoneNumber':
                        phone_number = item['Value']

                # Update payment record
                db.payments.update_one(
                    {'_id': payment['_id']},
                    {
                        '$set': {
                            'status': 'verified',
                            'mpesa_receipt_number': mpesa_receipt,
                            'mpesa_transaction_code': mpesa_receipt,
                            'mpesa_transaction_date': transaction_date,
                            'mpesa_phone_number': phone_number,
                            'verified_at': datetime.utcnow(),
                            'mpesa_callback_data': callback_data
                        }
                    }
                )

                logger.info(f"Payment verified: {payment['_id']}, receipt: {mpesa_receipt}")

                # Update invoice
                invoice = db.invoices.find_one({
                    '_id': payment['invoice_id'],
                    'owner_admin_id': payment.get('owner_admin_id')
                })

                if invoice:
                    new_balance = invoice['balance'] - payment['amount']
                    credit_amount = 0

                    # Handle overpayment
                    if new_balance < 0:
                        credit_amount = abs(new_balance)
                        db.users.update_one(
                            {'_id': payment['tenant_id'], 'owner_admin_id': invoice.get('owner_admin_id')},
                            {'$inc': {'credit_balance': credit_amount}}
                        )
                        db.payments.update_one(
                            {'_id': payment['_id']},
                            {'$set': {'overpayment_amount': credit_amount}}
                        )
                        new_balance = 0
                        logger.info(f"Overpayment credited: {credit_amount}")

                    new_status = 'paid' if new_balance <= 0 else 'partial'

                    # Update invoice
                    db.invoices.update_one(
                        {'_id': payment['invoice_id']},
                        {'$set': {
                            'balance': max(0, new_balance),
                            'status': new_status,
                            'last_payment_date': datetime.utcnow()
                        }}
                    )

                    logger.info(f"Invoice updated: {invoice['invoice_number']}, status: {new_status}")

                    # Auto-reset meters if fully paid and utility invoice
                    if new_status == 'paid' and invoice.get('invoice_type') == 'utility':
                        tenant_meters = list(db.meters.find({
                            'tenant_id': payment['tenant_id'],
                            'owner_admin_id': invoice.get('owner_admin_id'),
                            'last_reading': {'$gt': 0}
                        }))

                        if tenant_meters:
                            for meter in tenant_meters:
                                db.meter_resets.insert_one({
                                    'owner_admin_id': invoice['owner_admin_id'],
                                    'meter_id': meter['_id'],
                                    'meter_number': meter['meter_number'],
                                    'old_reading': meter['last_reading'],
                                    'reset_date': datetime.utcnow(),
                                    'reset_by': 'System (Auto-reset after M-Pesa payment)',
                                    'tenant_id': payment['tenant_id'],
                                    'reason': f'Automatic reset after invoice {invoice["invoice_number"]} M-Pesa payment',
                                    'payment_id': payment['_id']
                                })

                            db.meters.update_many(
                                {'_id': {'$in': [m['_id'] for m in tenant_meters]}},
                                {'$set': {'last_reading': 0, 'reset_date': datetime.utcnow()}}
                            )
                            logger.info(f"Auto-reset {len(tenant_meters)} meters")

                    # Send confirmation email
                    tenant = db.users.find_one({'_id': payment['tenant_id']})
                    if tenant:
                        try:
                            send_payment_confirmation(
                                tenant['email'],
                                tenant['full_name'],
                                invoice['invoice_number'],
                                payment['amount'],
                                'verified'
                            )
                        except Exception as e:
                            logger.error(f"Email notification failed: {e}")

                # Mark callback as processed
                db.mpesa_callbacks.update_one(
                    {'data.Body.stkCallback.CheckoutRequestID': checkout_request_id},
                    {'$set': {'processed': True}}
                )

            except Exception as e:
                logger.error(f"Error processing successful payment: {e}", exc_info=True)

        else:
            # Payment failed
            logger.warning(f"Payment failed: {result_code} - {result_desc}")
            db.payments.update_one(
                {'_id': payment['_id']},
                {
                    '$set': {
                        'status': 'failed',
                        'mpesa_callback_data': callback_data,
                        'failed_at': datetime.utcnow(),
                        'failure_reason': result_desc,
                        'mpesa_result_code': result_code
                    }
                }
            )

        return jsonify({'ResultCode': 0, 'ResultDesc': 'Accepted'}), 200

    except Exception as e:
        logger.error(f"M-Pesa callback error: {e}", exc_info=True)
        return jsonify({'ResultCode': 1, 'ResultDesc': 'Failed'}), 200



@app.route('/api/mpesa/check-status/<payment_id>', methods=['GET'])
@tenant_required
def check_mpesa_payment_status(payment_id):
    """Check status of M-Pesa payment"""
    try:
        tenant_id = ObjectId(session.get('user_id'))

        payment = db.payments.find_one({
            '_id': ObjectId(payment_id),
            'tenant_id': tenant_id
        })

        if not payment:
            return jsonify({'success': False, 'error': 'Payment not found'}), 404

        return jsonify({
            'success': True,
            'status': payment.get('status', 'pending'),
            'amount': payment.get('amount', 0),
            'payment_method': payment.get('payment_method_name', 'M-Pesa'),
            'mpesa_receipt': payment.get('mpesa_receipt_number'),
            'created_at': payment.get('created_at').isoformat() if payment.get('created_at') else None,
            'verified_at': payment.get('verified_at').isoformat() if payment.get('verified_at') else None,
            'failure_reason': payment.get('failure_reason')
        })

    except Exception as e:
        logger.error(f"Error checking payment status: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500



@app.route('/admin/payment-deadline-settings', methods=['GET', 'POST'])
@admin_required
def configure_payment_deadline():
    """Manage payment deadline settings - configure rent and utility payment deadlines"""
    admin_id = ObjectId(session.get('user_id'))
    
    if request.method == 'POST':
        try:
            # Utility deadline fields
            utility_deadline_days = int(request.form.get('utility_deadline_days', 0))
            utility_deadline_hours = int(request.form.get('utility_deadline_hours', 0))
            utility_deadline_minutes = int(request.form.get('utility_deadline_minutes', 0))
            reminder_days = int(request.form.get('reminder_days', 5))
            
            # Validation for utility deadline
            if utility_deadline_days < 0 or utility_deadline_days > 90:
                flash('Utility deadline days must be between 0-90', 'warning')
                return redirect(url_for('configure_payment_deadline'))
            
            if utility_deadline_hours < 0 or utility_deadline_hours > 23:
                flash('Hours must be between 0-23', 'warning')
                return redirect(url_for('configure_payment_deadline'))
            
            if utility_deadline_minutes < 0 or utility_deadline_minutes > 59:
                flash('Minutes must be between 0-59', 'warning')
                return redirect(url_for('configure_payment_deadline'))
            
            if reminder_days < 0:
                flash('Reminder days must be 0 or greater', 'warning')
                return redirect(url_for('configure_payment_deadline'))
            
            db.payment_settings.update_one(
                {'owner_admin_id': admin_id},
                {
                    '$set': {
                        'utility_deadline_days': utility_deadline_days,
                        'utility_deadline_hours': utility_deadline_hours,
                        'utility_deadline_minutes': utility_deadline_minutes,
                        'reminder_days': reminder_days,
                        'updated_at': datetime.utcnow()
                    }
                },
                upsert=True
            )
            
            flash('Payment deadline settings updated successfully!', 'success')
            return redirect(url_for('configure_payment_deadline'))
        
        except ValueError:
            flash('Invalid input. Please enter valid numbers', 'danger')
            return redirect(url_for('configure_payment_deadline'))
        except Exception as e:
            logger.error(f"Error updating payment settings: {e}")
            flash('Error updating settings', 'danger')
            return redirect(url_for('configure_payment_deadline'))
    
    # Get current settings
    settings = db.payment_settings.find_one({'owner_admin_id': admin_id})
    if not settings:
        settings = {
            'utility_deadline_days': 0,
            'utility_deadline_hours': 0,
            'utility_deadline_minutes': 0,
            'reminder_days': 5
        }
    
    return render_template('admin/payment_deadline_settings.html', settings=settings)


# SEND PAYMENT REMINDERS
@app.route('/admin/send-payment-reminders', methods=['POST'])
@admin_required
def send_payment_reminders():
    """Send payment reminders to tenants with unpaid invoices"""
    try:
        admin_id = ObjectId(session.get('user_id'))
        
        # Find all unpaid invoices
        unpaid_invoices = list(db.invoices.find({
            'owner_admin_id': admin_id,
            'balance': {'$gt': 0},
            'status': {'$in': ['pending', 'partial', 'overdue']}
        }))
        
        reminders_sent = 0
        
        for invoice in unpaid_invoices:
            tenant = db.users.find_one({'_id': invoice['tenant_id']})
            if not tenant:
                continue
            
            # Check if due date is approaching or passed
            due_date = invoice.get('due_date')
            days_until_due = (due_date - datetime.utcnow()).days if due_date else 0
            
            try:
                if days_until_due < 0:
                    # Overdue - send overdue notice
                    from utils.email_service import send_overdue_notice
                    send_overdue_notice(
                        tenant['email'],
                        tenant['full_name'],
                        invoice['invoice_number'],
                        f"{invoice['balance']:.2f}",
                        abs(days_until_due)
                    )
                    
                    # Update invoice status to overdue
                    db.invoices.update_one(
                        {'_id': invoice['_id']},
                        {'$set': {'status': 'overdue'}}
                    )
                else:
                    # Not yet overdue - send reminder
                    from utils.email_service import send_payment_reminder
                    send_payment_reminder(
                        tenant['email'],
                        tenant['full_name'],
                        invoice['invoice_number'],
                        f"{invoice['balance']:.2f}",
                        due_date.strftime('%B %d, %Y') if due_date else 'N/A'
                    )
                
                reminders_sent += 1
                
                # Log reminder
                db.payment_reminders.insert_one({
                    'owner_admin_id': admin_id,
                    'invoice_id': invoice['_id'],
                    'tenant_id': invoice['tenant_id'],
                    'sent_at': datetime.utcnow(),
                    'reminder_type': 'overdue' if days_until_due < 0 else 'upcoming'
                })
            
            except Exception as e:
                logger.error(f"Error sending reminder for invoice {invoice['invoice_number']}: {e}")
        
        flash(f'Payment reminders sent to {reminders_sent} tenant(s)!', 'success')
    
    except Exception as e:
        logger.error(f"Error sending payment reminders: {e}")
        flash('Error sending reminders', 'danger')
    
    return redirect(url_for('invoices'))


# VIEW PAYMENT REMINDERS SENT
@app.route('/admin/payment-reminders')
@admin_required
def view_payment_reminders():
    """View history of payment reminders sent"""
    admin_id = ObjectId(session.get('user_id'))
    
    reminders = list(db.payment_reminders.find(
        {'owner_admin_id': admin_id}
    ).sort('sent_at', -1).limit(100))
    
    # Enrich with invoice and tenant details
    for reminder in reminders:
        invoice = db.invoices.find_one({'_id': reminder['invoice_id']})
        tenant = db.users.find_one({'_id': reminder['tenant_id']})
        
        reminder['invoice_number'] = invoice['invoice_number'] if invoice else 'N/A'
        reminder['tenant_name'] = tenant['full_name'] if tenant else 'N/A'
    
    return render_template('admin/payment_reminders.html', reminders=reminders)


# MARK INVOICE FOR PAYMENT FOLLOW-UP
@app.route('/admin/invoices/<invoice_id>/mark-followup', methods=['POST'])
@admin_required
def mark_invoice_followup(invoice_id):
    """Mark invoice for follow-up (unpaid)"""
    try:
        admin_id = ObjectId(session.get('user_id'))
        invoice = db.invoices.find_one({
            '_id': ObjectId(invoice_id),
            'owner_admin_id': admin_id
        })
        
        if not invoice:
            flash('Invoice not found', 'danger')
            return redirect(url_for('invoices'))
        
        if invoice['balance'] <= 0:
            flash('Invoice is already fully paid', 'warning')
            return redirect(url_for('invoices'))
        
        # Mark invoice status as "pending_followup"
        db.invoices.update_one(
            {'_id': ObjectId(invoice_id)},
            {
                '$set': {
                    'marked_for_followup': True,
                    'followup_date': datetime.utcnow(),
                    'followup_status': request.form.get('followup_status', 'pending')
                }
            }
        )
        
        # Create notification for admin
        db.notifications.insert_one({
            'owner_admin_id': admin_id,
            'type': 'invoice_followup',
            'invoice_id': ObjectId(invoice_id),
            'message': f"Invoice {invoice['invoice_number']} marked for follow-up",
            'created_at': datetime.utcnow(),
            'read': False
        })
        
        flash(f'Invoice {invoice["invoice_number"]} marked for follow-up', 'success')
    
    except Exception as e:
        logger.error(f"Error marking invoice for follow-up: {e}")
        flash('Error marking invoice', 'danger')
    
    return redirect(url_for('invoices'))


# VIEW INVOICES PENDING PAYMENT FOLLOW-UP
@app.route('/admin/invoices/followup/list')
@admin_required
def invoices_pending_followup():
    """View invoices pending payment follow-up"""
    admin_id = ObjectId(session.get('user_id'))
    
    followup_invoices = list(db.invoices.find({
        'owner_admin_id': admin_id,
        'marked_for_followup': True,
        'balance': {'$gt': 0}
    }).sort('followup_date', -1))
    
    # Enrich with tenant details
    for invoice in followup_invoices:
        tenant = db.users.find_one({'_id': invoice['tenant_id']})
        invoice['tenant_name'] = tenant['full_name'] if tenant else 'N/A'
        invoice['tenant_phone'] = tenant['phone'] if tenant else 'N/A'
        invoice['tenant_email'] = tenant['email'] if tenant else 'N/A'
    
    return render_template('admin/invoices_followup.html', invoices=followup_invoices)


@app.route('/api/m-pesa/callback', methods=['POST'])
@tenant_required
def check_payment_status(payment_id):
    """Check status of a payment"""
    try:
        tenant_id = ObjectId(session.get('user_id'))

        payment = db.payments.find_one({
            '_id': ObjectId(payment_id),
            'tenant_id': tenant_id
        })

        if not payment:
            return jsonify({'success': False, 'error': 'Payment not found'}), 404

        return jsonify({
            'success': True,
            'status': payment.get('status', 'pending'),
            'amount': payment.get('amount', 0),
            'payment_method': payment.get('payment_method_name', 'Unknown'),
            'created_at': payment.get('created_at').isoformat() if payment.get('created_at') else None,
            'verified_at': payment.get('verified_at').isoformat() if payment.get('verified_at') else None
        })

    except Exception as e:
        logger.error(f"Error checking payment status: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/tenant/statistics')
@tenant_required
def tenant_statistics():
    """Get tenant statistics and summary"""
    try:
        tenant_id = ObjectId(session.get('user_id'))

        total_invoices = db.invoices.count_documents({'tenant_id': tenant_id})
        pending_invoices = db.invoices.count_documents({
            'tenant_id': tenant_id,
            'status': {'$in': ['pending', 'partial']}
        })
        paid_invoices = db.invoices.count_documents({
            'tenant_id': tenant_id,
            'status': 'paid'
        })

        all_invoices = list(db.invoices.find({'tenant_id': tenant_id}))
        total_billed = sum(inv.get('total_amount', 0) for inv in all_invoices)
        total_paid = sum(inv.get('total_amount', 0) - inv.get('balance', 0) for inv in all_invoices)
        total_outstanding = sum(
            inv.get('balance', 0) for inv in all_invoices if inv.get('status') in ['pending', 'partial'])

        tenant = db.users.find_one({'_id': tenant_id})
        credit_balance = tenant.get('credit_balance', 0) if tenant else 0

        meters_count = db.meters.count_documents({'tenant_id': tenant_id})

        return jsonify({
            'success': True,
            'statistics': {
                'total_invoices': total_invoices,
                'pending_invoices': pending_invoices,
                'paid_invoices': paid_invoices,
                'total_billed': round(total_billed, 2),
                'total_paid': round(total_paid, 2),
                'total_outstanding': round(total_outstanding, 2),
                'credit_balance': round(credit_balance, 2),
                'meters_count': meters_count
            }
        })

    except Exception as e:
        logger.error(f"Error fetching tenant statistics: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/admin/statistics')
@admin_required
def admin_statistics():
    """Get admin statistics and summary"""
    try:
        admin_id = ObjectId(session.get('user_id'))

        properties_count = db.properties.count_documents({'owner_admin_id': admin_id})
        tenants_count = db.users.count_documents({
            'owner_admin_id': admin_id,
            'role': 'tenant',
            'is_active': True
        })
        meters_count = db.meters.count_documents({
            'owner_admin_id': admin_id,
            'is_assigned': True
        })

        all_invoices = list(db.invoices.find({'owner_admin_id': admin_id}))
        pending_invoices = sum(1 for inv in all_invoices if inv.get('status') in ['pending', 'partial'])

        total_revenue = sum(inv.get('total_amount', 0) - inv.get('balance', 0) for inv in all_invoices)
        outstanding_balance = sum(
            inv.get('balance', 0) for inv in all_invoices if inv.get('status') in ['pending', 'partial'])

        current_month_start = datetime(datetime.utcnow().year, datetime.utcnow().month, 1)
        monthly_invoices = [inv for inv in all_invoices if inv.get('invoice_date', datetime.min) >= current_month_start]
        monthly_revenue = sum(inv.get('total_amount', 0) - inv.get('balance', 0) for inv in monthly_invoices)

        total_units = sum(p.get('units_count', 0) for p in db.properties.find({'owner_admin_id': admin_id}))
        occupied_units = tenants_count
        vacant_units = total_units - occupied_units
        occupancy_rate = (occupied_units / total_units * 100) if total_units > 0 else 0

        return jsonify({
            'success': True,
            'statistics': {
                'properties': properties_count,
                'tenants': tenants_count,
                'meters': meters_count,
                'pending_invoices': pending_invoices,
                'total_revenue': round(total_revenue, 2),
                'monthly_revenue': round(monthly_revenue, 2),
                'outstanding_balance': round(outstanding_balance, 2),
                'total_units': total_units,
                'occupied_units': occupied_units,
                'vacant_units': vacant_units,
                'occupancy_rate': round(occupancy_rate, 2)
            }
        })

    except Exception as e:
        logger.error(f"Error fetching admin statistics: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# HELPER FUNCTION FOR NOTICE EMAILS
def send_notice_email(recipient_email, recipient_name, title, message, priority):
    """Send notice via email"""
    from flask_mail import Message as MailMessage

    priority_colors = {
        'urgent': '#dc3545',
        'high': '#fd7e14',
        'normal': '#0d6efd',
        'low': '#6c757d'
    }

    priority_icons = {
        'urgent': '',
        'high': '',
        'normal': '',
        'low': ''
    }

    msg = MailMessage(
        subject=f"{priority_icons.get(priority, 'ℹ')} {title}",
        recipients=[recipient_email],
        html=f"""
        <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto;">
            <div style="background: {priority_colors.get(priority, '#0d6efd')}; color: white; padding: 20px; text-align: center;">
                <h2 style="margin: 0;">{priority_icons.get(priority, 'ℹ')} {title}</h2>
                <p style="margin: 5px 0 0 0; opacity: 0.9;">Priority: {priority.upper()}</p>
            </div>

            <div style="padding: 30px; background: #f8f9fa;">
                <p style="margin: 0 0 10px 0;">Dear {recipient_name},</p>

                <div style="background: white; padding: 20px; border-radius: 5px; margin: 20px 0;">
                    {message.replace(chr(10), '<br>')}
                </div>

                <p style="margin: 20px 0 0 0; color: #6c757d; font-size: 14px;">
                    This is an automated notification from your property management system.
                </p>
            </div>

            <div style="background: #e9ecef; padding: 15px; text-align: center; font-size: 12px; color: #6c757d;">
                <p style="margin: 0;">Utility360 Property Management System</p>
            </div>
        </div>
        """
    )

    mail.send(msg)


if __name__ == '__main__':
    app.run(debug=True)