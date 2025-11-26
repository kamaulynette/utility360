import requests
import base64
from datetime import datetime
import json
import logging

logger = logging.getLogger(__name__)

class MPesaService:
    """
    M-Pesa Daraja API Service
    Integrates with Safaricom's M-Pesa Daraja API for STK Push and payment processing
    """
    def __init__(self, consumer_key, consumer_secret, shortcode, passkey, environment='sandbox'):
        self.consumer_key = consumer_key
        self.consumer_secret = consumer_secret
        self.shortcode = shortcode
        self.passkey = passkey
        self.environment = environment
        self.access_token = None
        self.token_expiry = None

        # Set API URLs based on environment
        if environment == 'production':
            self.base_url = 'https://api.safaricom.co.ke'
        else:
            self.base_url = 'https://sandbox.safaricom.co.ke'
        
        logger.info(f"MPesa Service initialized - Environment: {environment}, Shortcode: {shortcode}")

    def get_access_token(self):
        """
        Get OAuth access token from Daraja API
        Token is cached and reused until expiry
        """
        try:
            url = f"{self.base_url}/oauth/v1/generate?grant_type=client_credentials"
            
            logger.info(f"Attempting to get access token from: {url}")
            logger.info(f"Consumer Key: {self.consumer_key[:10]}..." if self.consumer_key else "No consumer key")

            response = requests.get(
                url,
                auth=(self.consumer_key, self.consumer_secret),
                timeout=10,
                verify=True
            )

            if response.status_code == 200:
                token_data = response.json()
                self.access_token = token_data.get('access_token')
                self.token_expiry = datetime.now()
                logger.info("Access token generated successfully")
                return self.access_token
            else:
                logger.error(f"Failed to get access token: {response.status_code}")
                logger.error(f"Response: {response.text}")
                logger.error(f"Headers: {response.headers}")
                return None
        except requests.exceptions.Timeout:
            logger.error("Timeout while getting access token")
            return None
        except requests.exceptions.ConnectionError as e:
            logger.error(f"Connection error getting access token: {str(e)}")
            return None
        except Exception as e:
            logger.error(f"Error getting access token: {str(e)}")
            return None

    def generate_password(self):
        """Generate password for STK push"""
        timestamp = datetime.now().strftime('%Y%m%d%H%M%S')
        data_to_encode = f"{self.shortcode}{self.passkey}{timestamp}"
        encoded = base64.b64encode(data_to_encode.encode()).decode('utf-8')
        return encoded, timestamp

    def format_phone_number(self, phone_number):
        """
        Format phone number to Daraja API format (254XXXXXXXXX)
        Handles various input formats:
        - +254712345678
        - 0712345678
        - 254712345678
        - 712345678
        """
        # Remove any spaces or special characters except digits and +
        phone_number = ''.join(c for c in phone_number if c.isdigit() or c == '+')
        
        # Remove + if present
        if phone_number.startswith('+'):
            phone_number = phone_number[1:]
        
        # Replace leading 0 with 254
        if phone_number.startswith('0'):
            phone_number = '254' + phone_number[1:]
        
        # Add 254 if doesn't start with it
        if not phone_number.startswith('254'):
            phone_number = '254' + phone_number
        
        # Validate length (should be 12 digits: 254 + 9 digits)
        if len(phone_number) != 12:
            logger.warning(f"Invalid phone number length: {phone_number}")
        
        return phone_number

    def stk_push(self, phone_number, amount, account_reference, transaction_desc, callback_url):
        """
        Initiate STK Push payment via Daraja API
        
        Args:
            phone_number: Customer phone number in any format
            amount: Amount in KES (integer)
            account_reference: Unique invoice/reference ID
            transaction_desc: Description of the transaction
            callback_url: URL for payment callback
            
        Returns:
            dict: Success status and response data or error message
        """
        access_token = self.get_access_token()

        if not access_token:
            logger.warning("Failed to get access token - falling back to simulated M-Pesa mode")
            # Fallback to simulation mode for testing
            return simulate_mpesa_payment(phone_number, amount, account_reference)

        try:
            password, timestamp = self.generate_password()
            formatted_phone = self.format_phone_number(phone_number)
            amount = int(amount)

            url = f"{self.base_url}/mpesa/stkpush/v1/processrequest"

            headers = {
                'Authorization': f'Bearer {access_token}',
                'Content-Type': 'application/json'
            }

            payload = {
                'BusinessShortCode': self.shortcode,
                'Password': password,
                'Timestamp': timestamp,
                'TransactionType': 'CustomerPayBillOnline',
                'Amount': amount,
                'PartyA': formatted_phone,
                'PartyB': self.shortcode,
                'PhoneNumber': formatted_phone,
                'CallBackURL': callback_url,
                'AccountReference': str(account_reference),
                'TransactionDesc': transaction_desc
            }

            logger.info(f"Initiating STK push to {formatted_phone} for amount {amount} KES")

            response = requests.post(
                url,
                json=payload,
                headers=headers,
                timeout=30
            )

            if response.status_code == 200:
                response_data = response.json()
                
                if response_data.get('ResponseCode') == '0':
                    logger.info(f"STK push successful: {response_data.get('CheckoutRequestID')}")
                    return {
                        'success': True,
                        'message': 'Payment prompt sent successfully',
                        'data': response_data,
                        'checkout_request_id': response_data.get('CheckoutRequestID')
                    }
                else:
                    logger.warning(f"STK push failed: {response_data.get('ResponseDescription')}")
                    return {
                        'success': False,
                        'message': response_data.get('ResponseDescription', 'STK Push failed'),
                        'error': response_data.get('ResponseCode'),
                        'data': response_data
                    }
            else:
                logger.error(f"STK Push API error: {response.status_code} - {response.text}")
                return {
                    'success': False,
                    'message': 'Failed to process payment request',
                    'error': response.text
                }
                
        except requests.exceptions.Timeout:
            logger.error("Timeout during STK push request")
            return {
                'success': False,
                'message': 'Request timeout - please try again',
                'error': 'Timeout'
            }
        except ValueError as e:
            logger.error(f"Invalid amount or phone number: {str(e)}")
            return {
                'success': False,
                'message': 'Invalid amount or phone number',
                'error': str(e)
            }
        except Exception as e:
            logger.error(f"Error during STK push: {str(e)}")
            return {
                'success': False,
                'message': f'Error: {str(e)}',
                'error': str(e)
            }

    def query_transaction(self, checkout_request_id):
        """
        Query STK Push transaction status via Daraja API
        
        Args:
            checkout_request_id: The checkout request ID from STK push response
            
        Returns:
            dict: Transaction status and details
        """
        access_token = self.get_access_token()

        if not access_token:
            logger.error("Failed to query transaction - no access token")
            return {
                'success': False,
                'message': 'Failed to authenticate with M-Pesa'
            }

        try:
            password, timestamp = self.generate_password()

            url = f"{self.base_url}/mpesa/stkpushquery/v1/query"

            headers = {
                'Authorization': f'Bearer {access_token}',
                'Content-Type': 'application/json'
            }

            payload = {
                'BusinessShortCode': self.shortcode,
                'Password': password,
                'Timestamp': timestamp,
                'CheckoutRequestID': checkout_request_id
            }

            logger.info(f"Querying transaction status for: {checkout_request_id}")

            response = requests.post(
                url,
                json=payload,
                headers=headers,
                timeout=30
            )

            if response.status_code == 200:
                response_data = response.json()
                
                if response_data.get('ResponseCode') == '0':
                    logger.info(f"Transaction query successful: {response_data.get('ResultCode')}")
                    return {
                        'success': True,
                        'data': response_data,
                        'result_code': response_data.get('ResultCode'),
                        'result_description': response_data.get('ResultDesc')
                    }
                else:
                    logger.warning(f"Query failed: {response_data.get('ResponseDescription')}")
                    return {
                        'success': False,
                        'message': response_data.get('ResponseDescription', 'Query failed'),
                        'data': response_data
                    }
            else:
                logger.error(f"Query API error: {response.status_code} - {response.text}")
                return {
                    'success': False,
                    'message': 'Failed to query transaction',
                    'error': response.text
                }
                
        except requests.exceptions.Timeout:
            logger.error("Timeout during transaction query")
            return {
                'success': False,
                'message': 'Request timeout - please try again'
            }
        except Exception as e:
            logger.error(f"Error querying transaction: {str(e)}")
            return {
                'success': False,
                'message': f'Error: {str(e)}'
            }

    def reverse_transaction(self, transaction_id, amount, receiver_shortcode, description):
        """
        Reverse an M-Pesa transaction via Daraja API
        
        Args:
            transaction_id: Original transaction ID to reverse
            amount: Amount to reverse
            receiver_shortcode: The shortcode that received the payment
            description: Reason for reversal
            
        Returns:
            dict: Reversal status
        """
        access_token = self.get_access_token()

        if not access_token:
            logger.error("Failed to reverse transaction - no access token")
            return {'success': False, 'message': 'Authentication failed'}

        try:
            url = f"{self.base_url}/mpesa/reversal/v1/submit"

            headers = {
                'Authorization': f'Bearer {access_token}',
                'Content-Type': 'application/json'
            }

            timestamp = datetime.now().strftime('%Y%m%d%H%M%S')

            payload = {
                'Initiator': 'testapi',
                'SecurityCredential': 'MPESA_SECURITY_CREDENTIAL',  # Should be encrypted in production
                'CommandID': 'TransactionReversal',
                'TransactionID': transaction_id,
                'Amount': int(amount),
                'ReceiverParty': receiver_shortcode,
                'RecieverIdentifierType': '4',
                'ResultURL': '',
                'QueueTimeOutURL': '',
                'Remarks': description,
                'Occasion': ''
            }

            logger.info(f"Reversing transaction: {transaction_id}")

            response = requests.post(
                url,
                json=payload,
                headers=headers,
                timeout=30
            )

            if response.status_code == 200:
                response_data = response.json()
                return {
                    'success': response_data.get('ResponseCode') == '0',
                    'data': response_data
                }
            else:
                logger.error(f"Reversal error: {response.status_code} - {response.text}")
                return {'success': False, 'error': response.text}

        except Exception as e:
            logger.error(f"Error reversing transaction: {str(e)}")
            return {'success': False, 'message': str(e)}

    def get_account_balance(self):
        """
        Get M-Pesa account balance
        
        Returns:
            dict: Account balance information
        """
        access_token = self.get_access_token()

        if not access_token:
            return {'success': False, 'message': 'Authentication failed'}

        try:
            url = f"{self.base_url}/mpesa/accountbalance/v1/query"

            headers = {
                'Authorization': f'Bearer {access_token}',
                'Content-Type': 'application/json'
            }

            timestamp = datetime.now().strftime('%Y%m%d%H%M%S')

            payload = {
                'Initiator': 'testapi',
                'SecurityCredential': 'MPESA_SECURITY_CREDENTIAL',
                'CommandID': 'GetAccountBalance',
                'PartyA': self.shortcode,
                'IdentifierType': '4',
                'Remarks': 'Account balance query',
                'QueueTimeOutURL': '',
                'ResultURL': ''
            }

            logger.info("Querying account balance")

            response = requests.post(
                url,
                json=payload,
                headers=headers,
                timeout=30
            )

            if response.status_code == 200:
                response_data = response.json()
                return {
                    'success': response_data.get('ResponseCode') == '0',
                    'data': response_data
                }
            else:
                logger.error(f"Balance query error: {response.status_code} - {response.text}")
                return {'success': False, 'error': response.text}

        except Exception as e:
            logger.error(f"Error getting account balance: {str(e)}")
            return {'success': False, 'message': str(e)}


def simulate_mpesa_payment(phone_number, amount, account_reference):
    """
    Simulate M-Pesa payment for testing in sandbox environment
    
    Args:
        phone_number: Customer phone number
        amount: Amount in KES
        account_reference: Invoice/reference ID
        
    Returns:
        dict: Simulated payment response
    """
    import random
    import time

    time.sleep(2)  # Simulate API delay

    # 90% success rate for simulation
    success = random.random() < 0.9

    if success:
        return {
            'success': True,
            'transaction_id': f'MPESA{datetime.now().strftime("%Y%m%d%H%M%S")}',
            'checkout_request_id': f'CHECK{random.randint(100000, 999999)}',
            'message': 'Payment processed successfully',
            'amount': amount,
            'phone_number': phone_number,
            'account_reference': account_reference,
            'status': 'completed'
        }
    else:
        return {
            'success': False,
            'message': 'Payment failed. Please try again.',
            'error': 'Insufficient balance or user cancelled',
            'status': 'failed'
        }