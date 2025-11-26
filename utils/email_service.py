from flask_mail import Mail, Message
from flask import render_template, current_app
from threading import Thread
from datetime import datetime

mail = Mail()

def send_async_email(app, msg):
    """Send email asynchronously"""
    with app.app_context():
        try:
            mail.send(msg)
        except Exception as e:
            print(f"Error sending email: {e}")

def send_email(subject, recipients, html_body, text_body=None):
    """Send email with HTML and optional text body"""
    app = current_app._get_current_object()
    msg = Message(
        subject=subject,
        recipients=recipients if isinstance(recipients, list) else [recipients],
        html=html_body,
        body=text_body
    )

    # Send asynchronously
    Thread(target=send_async_email, args=(app, msg)).start()

def send_invoice_notification(tenant_email, tenant_name, invoice_number, amount, due_date):
    """Send invoice notification email"""
    subject = f"New Invoice {invoice_number} - Utility360"
    html_body = render_template(
        'emails/invoice_notification.html',
        tenant_name=tenant_name,
        invoice_number=invoice_number,
        amount=amount,
        due_date=due_date,
        now=datetime.now()
    )
    send_email(subject, tenant_email, html_body)

def send_payment_confirmation(tenant_email, tenant_name, invoice_number, amount, status):
    """Send payment confirmation email"""
    subject = f"Payment Confirmation - Invoice {invoice_number}"
    html_body = render_template(
        'emails/payment_received.html',
        tenant_name=tenant_name,
        invoice_number=invoice_number,
        amount=amount,
        status=status,
        now=datetime.now()
    )
    send_email(subject, tenant_email, html_body)

def send_password_reset_email(user_email, reset_token, user_name):
    """Send password reset email"""
    subject = "Password Reset Request - Utility360"
    html_body = render_template(
        'emails/password_reset.html',
        user_name=user_name,
        reset_token=reset_token,
        now=datetime.now()
    )
    send_email(subject, user_email, html_body)

def send_payment_reminder(tenant_email, tenant_name, invoice_number, amount_due, due_date):
    """Send payment reminder email for unpaid invoices"""
    subject = f"⚠️ Payment Reminder - Invoice {invoice_number}"
    html_body = render_template(
        'emails/payment_reminder.html',
        tenant_name=tenant_name,
        invoice_number=invoice_number,
        amount_due=amount_due,
        due_date=due_date,
        now=datetime.now()
    )
    send_email(subject, tenant_email, html_body)

def send_overdue_notice(tenant_email, tenant_name, invoice_number, amount_due, days_overdue):
    """Send overdue payment notice"""
    subject = f"🔴 OVERDUE - Invoice {invoice_number} Payment Required"
    html_body = render_template(
        'emails/overdue_notice.html',
        tenant_name=tenant_name,
        invoice_number=invoice_number,
        amount_due=amount_due,
        days_overdue=days_overdue,
        now=datetime.now()
    )
    send_email(subject, tenant_email, html_body)

def send_bulk_payment_reminders(recipients_data):
    """Send payment reminders to multiple tenants"""
    for recipient in recipients_data:
        try:
            send_payment_reminder(
                recipient['email'],
                recipient['full_name'],
                recipient['invoice_number'],
                recipient['amount_due'],
                recipient['due_date']
            )
        except Exception as e:
            print(f"Error sending reminder to {recipient['email']}: {e}")