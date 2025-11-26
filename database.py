from pymongo import MongoClient, ASCENDING, DESCENDING
from datetime import datetime
import os
import logging
from bson.objectid import ObjectId

# Configure logger
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Database connection
try:
    client = MongoClient(
        os.getenv('MONGO_URI', 'mongodb://localhost:27017/'),
        serverSelectionTimeoutMS=5000
    )
    # Test connection
    client.server_info()
    db = client.U360
    logger.info("Database connection established successfully")
except Exception as e:
    logger.error(f"Failed to connect to database: {e}")
    raise


def ensure_payment_methods(admin_id):
    """Ensure default payment methods exist for admin"""
    try:
        # Validate admin_id
        if not admin_id:
            logger.error("Invalid admin_id provided")
            return False

        # Convert to ObjectId if string
        if isinstance(admin_id, str):
            admin_id = ObjectId(admin_id)

        # Check if payment methods already exist
        existing_count = db.payment_methods.count_documents({'owner_admin_id': admin_id})

        if existing_count == 0:
            # Create default payment methods
            default_methods = [
                {
                    'owner_admin_id': admin_id,
                    'method_type': 'mpesa',
                    'method_name': 'M-Pesa',
                    'name': 'M-Pesa',
                    'is_enabled': True,
                    'is_default': True,
                    'requires_receipt': False,
                    'prompt_message': 'Enter your M-Pesa phone number to receive STK push.',
                    'instructions': 'You will receive a prompt on your phone. Enter your M-Pesa PIN to complete payment.',
                    'created_at': datetime.utcnow(),
                    'updated_at': datetime.utcnow()
                },
                {
                    'owner_admin_id': admin_id,
                    'method_type': 'bank_transfer',
                    'method_name': 'Bank Transfer',
                    'name': 'Bank Transfer',
                    'is_enabled': True,
                    'is_default': False,
                    'requires_receipt': True,
                    'prompt_message': 'Upload your bank transfer receipt.',
                    'instructions': 'Transfer to: [Bank Details]. Upload receipt after payment.',
                    'created_at': datetime.utcnow(),
                    'updated_at': datetime.utcnow()
                },
                {
                    'owner_admin_id': admin_id,
                    'method_type': 'cash',
                    'method_name': 'Cash',
                    'name': 'Cash Payment',
                    'is_enabled': True,
                    'is_default': False,
                    'requires_receipt': True,
                    'prompt_message': 'Pay at office and upload receipt.',
                    'instructions': 'Visit our office during business hours to make cash payment.',
                    'created_at': datetime.utcnow(),
                    'updated_at': datetime.utcnow()
                },
                {
                    'owner_admin_id': admin_id,
                    'method_type': 'cheque',
                    'method_name': 'Cheque',
                    'name': 'Cheque Payment',
                    'is_enabled': False,
                    'is_default': False,
                    'requires_receipt': True,
                    'prompt_message': 'Provide cheque details and upload image.',
                    'instructions': 'Make cheque payable to [Company Name]. Upload cheque image for verification.',
                    'created_at': datetime.utcnow(),
                    'updated_at': datetime.utcnow()
                }
            ]

            db.payment_methods.insert_many(default_methods)
            logger.info(f"Created default payment methods for admin {admin_id}")
            return True

        logger.info(f"Payment methods already exist for admin {admin_id}")
        return False
    except Exception as e:
        logger.error(f"Error ensuring payment methods: {e}")
        return False


def initialize_database():
    """Initialize database with collections and indexes"""
    try:
        collections = {
            'users': {
                'indexes': [
                    ([('email', ASCENDING)], {'unique': True, 'sparse': True}),
                    ([('owner_admin_id', ASCENDING)], {}),
                    ([('role', ASCENDING)], {}),
                    ([('is_active', ASCENDING)], {}),
                    ([('created_at', DESCENDING)], {})
                ]
            },
            'properties': {
                'indexes': [
                    ([('owner_admin_id', ASCENDING)], {}),
                    ([('property_name', ASCENDING)], {}),
                    ([('property_type', ASCENDING)], {}),
                    ([('created_at', DESCENDING)], {})
                ]
            },
            'meters': {
                'indexes': [
                    ([('owner_admin_id', ASCENDING)], {}),
                    ([('property_id', ASCENDING)], {}),
                    ([('tenant_id', ASCENDING)], {}),
                    ([('meter_number', ASCENDING)], {'unique': True}),
                    ([('meter_type', ASCENDING)], {}),
                    ([('is_assigned', ASCENDING)], {}),
                    ([('unit_number', ASCENDING)], {}),
                    ([('created_at', DESCENDING)], {})
                ]
            },
            'readings': {
                'indexes': [
                    ([('owner_admin_id', ASCENDING)], {}),
                    ([('meter_id', ASCENDING)], {}),
                    ([('tenant_id', ASCENDING)], {}),
                    ([('reading_date', DESCENDING)], {}),
                    ([('created_at', DESCENDING)], {})
                ]
            },
            'invoices': {
                'indexes': [
                    ([('owner_admin_id', ASCENDING)], {}),
                    ([('tenant_id', ASCENDING)], {}),
                    ([('property_id', ASCENDING)], {}),
                    ([('invoice_number', ASCENDING)], {'unique': True}),
                    ([('status', ASCENDING)], {}),
                    ([('invoice_date', DESCENDING)], {}),
                    ([('due_date', ASCENDING)], {}),
                    ([('billing_period_start', DESCENDING)], {}),
                    ([('created_at', DESCENDING)], {})
                ]
            },
            'payments': {
                'indexes': [
                    ([('owner_admin_id', ASCENDING)], {}),
                    ([('tenant_id', ASCENDING)], {}),
                    ([('invoice_id', ASCENDING)], {}),
                    ([('status', ASCENDING)], {}),
                    ([('payment_method', ASCENDING)], {}),
                    ([('mpesa_checkout_request_id', ASCENDING)], {}),
                    ([('mpesa_receipt_number', ASCENDING)], {}),
                    ([('created_at', DESCENDING)], {}),
                    ([('verified_at', DESCENDING)], {})
                ]
            },
            'rates': {
                'indexes': [
                    ([('owner_admin_id', ASCENDING), ('utility_type', ASCENDING)], {'unique': True}),
                    ([('utility_type', ASCENDING)], {})
                ]
            },
            'payment_methods': {
                'indexes': [
                    ([('owner_admin_id', ASCENDING)], {}),
                    ([('method_type', ASCENDING)], {}),
                    ([('is_enabled', ASCENDING)], {}),
                    ([('is_default', ASCENDING)], {})
                ]
            },
            'password_resets': {
                'indexes': [
                    ([('email', ASCENDING)], {}),
                    ([('token', ASCENDING)], {'unique': True}),
                    ([('expires_at', ASCENDING)], {}),
                    ([('used', ASCENDING)], {}),
                    ([('created_at', DESCENDING)], {})
                ]
            },
            'meter_resets': {
                'indexes': [
                    ([('owner_admin_id', ASCENDING)], {}),
                    ([('meter_id', ASCENDING)], {}),
                    ([('tenant_id', ASCENDING)], {}),
                    ([('reset_date', DESCENDING)], {}),
                    ([('meter_number', ASCENDING)], {})
                ]
            },
            'notices': {
                'indexes': [
                    ([('owner_admin_id', ASCENDING)], {}),
                    ([('created_at', DESCENDING)], {}),
                    ([('recipient_type', ASCENDING)], {}),
                    ([('priority', ASCENDING)], {}),
                    ([('property_id', ASCENDING)], {})
                ]
            },
            'notifications': {
                'indexes': [
                    ([('user_id', ASCENDING), ('is_read', ASCENDING)], {}),
                    ([('notice_id', ASCENDING)], {}),
                    ([('owner_admin_id', ASCENDING)], {}),
                    ([('priority', ASCENDING)], {}),
                    ([('created_at', DESCENDING)], {})
                ]
            },
            'mpesa_callbacks': {
                'indexes': [
                    ([('created_at', DESCENDING)], {}),
                    ([('data.Body.stkCallback.CheckoutRequestID', ASCENDING)], {})
                ]
            }
        }

        print("\n" + "="*60)
        print("Initializing Utility360 Database...")
        print("="*60)

        for collection_name, config in collections.items():
            # Create collection if it doesn't exist
            if collection_name not in db.list_collection_names():
                db.create_collection(collection_name)
                print(f"✓ Created collection: {collection_name}")
            else:
                print(f"✓ Collection exists: {collection_name}")

            # Create indexes
            for index_spec, index_options in config['indexes']:
                try:
                    db[collection_name].create_index(index_spec, **index_options)
                except Exception as e:
                    if 'already exists' not in str(e).lower():
                        print(f"  ⚠ Warning on {collection_name}: {e}")

        print("="*60)
        print("✓ Database initialization complete!")
        print(f"Database: {db.name}")
        print(f"Collections: {len(db.list_collection_names())}")
        print("="*60 + "\n")

        return True

    except Exception as e:
        logger.error(f"Error during database initialization: {e}")
        print(f"\n✗ Database initialization failed: {e}")
        return False


def validate_database_integrity():
    """Validate and fix common database issues"""
    try:
        print("\nValidating database integrity...")
        print("="*60)

        issues_fixed = 0

        # 1. Fix tenants without credit_balance
        result = db.users.update_many(
            {'role': 'tenant', 'credit_balance': {'$exists': False}},
            {'$set': {'credit_balance': 0.0}}
        )
        if result.modified_count > 0:
            print(f"✓ Fixed {result.modified_count} tenants without credit_balance")
            issues_fixed += result.modified_count

        # 2. Fix invoices without balance field
        invoices = list(db.invoices.find({'balance': {'$exists': False}}))
        for invoice in invoices:
            db.invoices.update_one(
                {'_id': invoice['_id']},
                {'$set': {'balance': invoice.get('total_amount', 0)}}
            )
        if len(invoices) > 0:
            print(f"✓ Fixed {len(invoices)} invoices without balance")
            issues_fixed += len(invoices)

        # 3. Fix invoices without credit_applied field
        result = db.invoices.update_many(
            {'credit_applied': {'$exists': False}},
            {'$set': {'credit_applied': 0.0}}
        )
        if result.modified_count > 0:
            print(f"✓ Fixed {result.modified_count} invoices without credit_applied")
            issues_fixed += result.modified_count

        # 4. Fix payments without status
        result = db.payments.update_many(
            {'status': {'$exists': False}},
            {'$set': {'status': 'pending'}}
        )
        if result.modified_count > 0:
            print(f"✓ Fixed {result.modified_count} payments without status")
            issues_fixed += result.modified_count

        # 5. Fix users without is_active field
        result = db.users.update_many(
            {'is_active': {'$exists': False}},
            {'$set': {'is_active': True}}
        )
        if result.modified_count > 0:
            print(f"✓ Fixed {result.modified_count} users without is_active")
            issues_fixed += result.modified_count

        # 6. Fix meters without last_reading field
        result = db.meters.update_many(
            {'last_reading': {'$exists': False}},
            {'$set': {'last_reading': 0}}
        )
        if result.modified_count > 0:
            print(f"✓ Fixed {result.modified_count} meters without last_reading")
            issues_fixed += result.modified_count

        # 7. Remove orphaned meter assignments (tenant doesn't exist)
        all_meters = list(db.meters.find({'tenant_id': {'$exists': True}}))
        orphaned_count = 0
        for meter in all_meters:
            tenant = db.users.find_one({'_id': meter['tenant_id']})
            if not tenant:
                db.meters.update_one(
                    {'_id': meter['_id']},
                    {
                        '$set': {'is_assigned': False},
                        '$unset': {'tenant_id': ''}
                    }
                )
                orphaned_count += 1
        if orphaned_count > 0:
            print(f"✓ Fixed {orphaned_count} orphaned meter assignments")
            issues_fixed += orphaned_count

        print("="*60)
        if issues_fixed == 0:
            print("✓ No integrity issues found!")
        else:
            print(f"✓ Fixed {issues_fixed} issues")
        print("="*60 + "\n")

        return True

    except Exception as e:
        logger.error(f"Error validating database: {e}")
        print(f"✗ Validation failed: {e}")
        return False


if __name__ == '__main__':
    try:
        # Initialize database
        if initialize_database():
            # Validate integrity
            validate_database_integrity()
            print("✓ Setup complete! You can now start the application.")
    except Exception as e:
        print(f"\n✗ Setup failed: {e}")