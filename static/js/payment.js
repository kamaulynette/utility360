// ============================================
// PAYMENT SYSTEM - COMPLETE VERSION
// Handles all payment methods WITHOUT M-Pesa transaction code
// ============================================

let paymentModal;
let paymentMethods = [];
let currentInvoiceId;
let currentInvoiceBalance;
// Tracks whether a STK Push was initiated for current modal session
let mpesaInitiated = false;

// Field requirements for each payment method
const FIELD_REQUIREMENTS = {
    // For M-Pesa we only require phone; screenshot is optional fallback
    mpesa: ['mpesa_phone'],
    bank_transfer: ['bank_name', 'bank_ref', 'bank_date', 'bank_file'],
    cheque: ['cheque_num', 'cheque_bank', 'cheque_date', 'cheque_file'],
    cash: ['cash_receipt', 'cash_date']
};

// ============================================
// INITIALIZATION
// ============================================
document.addEventListener('DOMContentLoaded', function() {
    console.log('🚀 Payment system initializing...');

    const modalEl = document.getElementById('paymentModal');
    if (modalEl) {
        paymentModal = new bootstrap.Modal(modalEl);
        console.log('✅ Payment modal initialized');
    } else {
        console.error('❌ Payment modal element not found');
        return;
    }

    // Load payment methods from API
    loadPaymentMethods();

    // Setup form submission
    setupPaymentForm();

    // Setup amount input validation
    setupAmountValidation();

    // Initialize M-Pesa STK Push button handler
    initMpesaStkButton();

    // Debug: Check all payment field divs
    console.log('🔍 Checking payment field divs:');
    ['mpesa', 'bank_transfer', 'cheque', 'cash'].forEach(method => {
        const div = document.getElementById(`${method}_fields`);
        console.log(`  ${method}_fields:`, div ? '✅ Found' : '❌ NOT FOUND');
    });

    console.log('✅ Payment system ready');
});

// ============================================
// LOAD PAYMENT METHODS
// ============================================
function loadPaymentMethods() {
    console.log('📡 Loading payment methods from API...');

    fetch('/api/payment-methods')
        .then(response => {
            if (!response.ok) {
                throw new Error(`HTTP ${response.status}`);
            }
            return response.json();
        })
        .then(data => {
            if (data.success && data.methods && data.methods.length > 0) {
                paymentMethods = data.methods;
                console.log(`✅ Loaded ${paymentMethods.length} payment methods:`,
                    paymentMethods.map(m => m.method_name).join(', '));
                populatePaymentMethods(data.methods);
            } else {
                console.warn('⚠️ No payment methods available');
                showError('No payment methods are currently available. Please contact management.');
            }
        })
        .catch(error => {
            console.error('❌ Error loading payment methods:', error);
            showError('Failed to load payment methods. Please refresh the page.');
        });
}

// ============================================
// POPULATE PAYMENT METHOD DROPDOWN
// ============================================
function populatePaymentMethods(methods) {
    const select = document.getElementById('payment_method');
    if (!select) {
        console.error('❌ Payment method select element not found');
        return;
    }

    // Clear existing options except the first one
    select.innerHTML = '<option value="">-- Select payment method --</option>';

    // Add payment methods
    methods.forEach(method => {
        const option = document.createElement('option');
        option.value = method.method_type;
        option.textContent = method.method_name || method.name;
        option.dataset.instructions = method.instructions || '';
        option.dataset.promptMessage = method.prompt_message || '';
        select.appendChild(option);
    });

    // Add change event listener
    select.addEventListener('change', handleMethodChange);

    console.log('✅ Payment methods populated in dropdown');
}

// ============================================
// HANDLE PAYMENT METHOD CHANGE
// ============================================
function handleMethodChange(e) {
    const value = e.target.value;

    console.log('💳 Payment method selected:', value || 'None');

    // Hide all fields first
    hideAllFields();

    if (!value) return;

    const option = e.target.selectedOptions[0];
    const instructions = option.dataset.instructions;
    const promptMessage = option.dataset.promptMessage;

    // Show relevant payment fields
    const fieldsDiv = document.getElementById(`${value}_fields`);

    if (fieldsDiv) {
        console.log(`✅ Showing fields for: ${value}`);
        fieldsDiv.style.display = 'block';
        setRequired(value, true);

        // Smooth scroll to fields after a brief delay
        setTimeout(() => {
            fieldsDiv.scrollIntoView({
                behavior: 'smooth',
                block: 'nearest'
            });
        }, 100);
    } else {
        console.error(`❌ Fields div not found for: ${value}_fields`);
    }

    // Show instructions if available
    const instructionsDiv = document.getElementById('payment_instructions');
    const instructionsText = document.getElementById('instructionsText');

    if (instructions && instructionsDiv && instructionsText) {
        instructionsDiv.style.display = 'block';
        instructionsText.innerHTML = instructions.replace(/\n/g, '<br>');
        console.log('✅ Instructions displayed');
    }

    // Show prompt message if available
    const promptDiv = document.getElementById('methodPrompt');
    if (promptMessage && promptDiv) {
        promptDiv.textContent = promptMessage;
        console.log('✅ Prompt message displayed');
    }
}

// ============================================
// HIDE ALL PAYMENT FIELDS
// ============================================
function hideAllFields() {
    document.querySelectorAll('.payment-fields').forEach(div => {
        div.style.display = 'none';

        // Reset and clear all inputs
        div.querySelectorAll('input, textarea, select').forEach(input => {
            input.required = false;
            if (input.type !== 'file') {
                input.value = '';
            } else {
                input.value = null;
            }
        });
    });

    // Hide instructions
    const instructionsDiv = document.getElementById('payment_instructions');
    if (instructionsDiv) {
        instructionsDiv.style.display = 'none';
    }

    // Clear prompt
    const promptDiv = document.getElementById('methodPrompt');
    if (promptDiv) {
        promptDiv.textContent = '';
    }
}

// ============================================
// SET REQUIRED FIELDS
// ============================================
function setRequired(method, isRequired) {
    const fields = FIELD_REQUIREMENTS[method] || [];

    fields.forEach(fieldId => {
        const element = document.getElementById(fieldId);
        if (element) {
            element.required = isRequired;
            console.log(`  ${fieldId}: required = ${isRequired}`);
        }
    });

    if (isRequired) {
        console.log(`✅ Required fields set for: ${method}`);
    }
}

// ============================================
// SETUP AMOUNT VALIDATION
// ============================================
function setupAmountValidation() {
    const amountInput = document.getElementById('amount');
    if (!amountInput) return;

    amountInput.addEventListener('input', function() {
        const value = parseFloat(this.value);
        const balance = currentInvoiceBalance || 0;

        if (value > balance) {
            const overpayment = value - balance;
            this.setCustomValidity('');
            console.log(`💰 Overpayment: KES ${overpayment.toFixed(2)} will be added to credit balance`);
        } else {
            this.setCustomValidity('');
        }
    });
}

// ============================================
// OPEN PAYMENT MODAL
// ============================================
function openPaymentModal(invoiceId, invoiceNumber, balance) {
    if (!paymentModal) {
        alert('Payment system not ready. Please refresh the page.');
        return;
    }

    console.log('💳 Opening payment modal for invoice:', invoiceNumber);

    currentInvoiceId = invoiceId;
    currentInvoiceBalance = balance;

    // Reset form
    const form = document.getElementById('paymentForm');
    if (form) {
        form.reset();
    }

    hideAllFields();

    // Set invoice details
    document.getElementById('invoiceId').value = invoiceId;
    document.getElementById('amount').value = balance.toFixed(2);
    document.getElementById('balanceAmount').textContent = balance.toFixed(2);

    // Show invoice number if provided
    if (invoiceNumber) {
        document.getElementById('invoiceNumber').value = invoiceNumber;
        document.getElementById('invoiceNumberDisplay').style.display = 'block';
    } else {
        document.getElementById('invoiceNumberDisplay').style.display = 'none';
    }

    // Show modal
    paymentModal.show();

    console.log('✅ Payment modal opened');
}

// ============================================
// SETUP PAYMENT FORM SUBMISSION
// ============================================
function setupPaymentForm() {
    const form = document.getElementById('paymentForm');
    if (!form) {
        console.error('❌ Payment form not found');
        return;
    }

    form.addEventListener('submit', function(e) {
        e.preventDefault();

        console.log('📝 Form submitted');

        if (validateForm()) {
            submitPayment();
        }
    });

    console.log('✅ Payment form setup complete');
}

// ============================================
// VALIDATE PAYMENT FORM
// ============================================
function validateForm() {
    console.log('🔍 Validating form...');

    const amount = parseFloat(document.getElementById('amount').value);
    const paymentMethod = document.getElementById('payment_method').value;

    // Validate amount
    if (!amount || amount <= 0) {
        console.error('❌ Invalid amount');
        return showError('Please enter a valid amount');
    }

    // Validate payment method
    if (!paymentMethod) {
        console.error('❌ No payment method selected');
        return showError('Please select a payment method');
    }

    // Check required fields for selected method
    const requiredFields = FIELD_REQUIREMENTS[paymentMethod] || [];

    for (let fieldId of requiredFields) {
        const element = document.getElementById(fieldId);
        if (!element) {
            console.error(`❌ Field not found: ${fieldId}`);
            continue;
        }

        if (element.type === 'file') {
            if (!element.files || element.files.length === 0) {
                console.error(`❌ File not uploaded: ${fieldId}`);
                return showError('Please upload the required file');
            }
            // Validate file size (max 5MB)
            const file = element.files[0];
            if (file.size > 5 * 1024 * 1024) {
                console.error(`❌ File too large: ${fieldId}`);
                return showError('File size must be less than 5MB');
            }
        } else {
            if (!element.value || !element.value.trim()) {
                console.error(`❌ Required field empty: ${fieldId}`);
                const label = element.previousElementSibling?.textContent || fieldId;
                return showError(`Please fill in: ${label.replace('*', '').trim()}`);
            }
        }
    }

    // Special validation for M-Pesa phone number
    if (paymentMethod === 'mpesa') {
        const phone = document.getElementById('mpesa_phone').value;
        if (!/^254\d{9}$/.test(phone)) {
            console.error('❌ Invalid M-Pesa phone format');
            return showError('Invalid phone number. Use format: 254XXXXXXXXX');
        }
    }

    // Validate dates are not in the future
    if (paymentMethod === 'bank_transfer' || paymentMethod === 'cheque' || paymentMethod === 'cash') {
        const dateField = document.getElementById(
            paymentMethod === 'bank_transfer' ? 'bank_date' :
            paymentMethod === 'cheque' ? 'cheque_date' :
            'cash_date'
        );

        if (dateField && dateField.value) {
            const selectedDate = new Date(dateField.value);
            const today = new Date();
            today.setHours(0, 0, 0, 0);

            if (selectedDate > today) {
                console.error('❌ Date is in the future');
                return showError('Payment date cannot be in the future');
            }
        }
    }

    console.log('✅ Form validation passed');
    return true;
}

// ============================================
// SUBMIT PAYMENT
// ============================================
function submitPayment() {
    console.log('📤 Submitting payment...');

    const paymentMethod = document.getElementById('payment_method')?.value;
    if (paymentMethod === 'mpesa' && mpesaInitiated) {
        // STK Push already initiated — instruct user to follow phone prompt
        showSuccess('STK Push already initiated. Please follow the prompt on your phone.');
        return;
    }

    const btn = document.getElementById('submitPaymentBtn');
    const spinner = document.getElementById('paymentSpinner');
    const form = document.getElementById('paymentForm');

    // Show loading state
    btn.disabled = true;
    spinner.classList.remove('d-none');
    btn.querySelector('i.fa-paper-plane')?.classList.add('d-none');

    // Prepare form data
    const formData = new FormData(form);

    // Log form data for debugging
    console.log('📦 Form data being sent:');
    for (let [key, value] of formData.entries()) {
        if (value instanceof File) {
            console.log(`  ${key}: ${value.name} (${value.size} bytes)`);
        } else {
            console.log(`  ${key}: ${value}`);
        }
    }

    // Submit to server
    fetch(`/tenant/invoice/${currentInvoiceId}/pay`, {
        method: 'POST',
        body: formData
    })
    .then(response => {
        console.log('📥 Response status:', response.status);
        return response.json();
    })
    .then(data => {
        console.log('📥 Server response:', data);

        btn.disabled = false;
        spinner.classList.add('d-none');
        btn.querySelector('i.fa-paper-plane')?.classList.remove('d-none');

        if (data.success) {
            console.log('✅ Payment submitted successfully');
            showSuccess(data.message || 'Payment submitted successfully! Awaiting admin verification.');

            // Close modal
            paymentModal.hide();

            // Reload page after 2 seconds
            setTimeout(() => {
                window.location.reload();
            }, 2000);
        } else {
            console.error('❌ Payment submission failed:', data.message);
            showError(data.message || 'Payment submission failed. Please try again.');
        }
    })
    .catch(error => {
        console.error('❌ Network error:', error);

        btn.disabled = false;
        spinner.classList.add('d-none');
        btn.querySelector('i.fa-paper-plane')?.classList.remove('d-none');

        showError('Failed to submit payment. Please check your connection and try again.');
    });
}

// ============================================
// M-PESA STK PUSH HELPERS
// ============================================

function initMpesaStkButton() {
    const btn = document.getElementById('mpesa_stk_btn');
    if (!btn) return;

    btn.addEventListener('click', function(e) {
        e.preventDefault();
        initiateStkPush();
    });
}

async function initiateStkPush() {
    const btn = document.getElementById('mpesa_stk_btn');
    const statusDiv = document.getElementById('mpesa_status');
    const phoneEl = document.getElementById('mpesa_phone');
    const amountEl = document.getElementById('amount');

    if (!phoneEl || !amountEl || !currentInvoiceId) {
        return showError('Missing payment details. Refresh and try again.');
    }

    const phone = phoneEl.value.trim();
    const amount = parseFloat(amountEl.value);

    if (!/^254\d{9}$/.test(phone)) {
        return showError('Invalid phone number. Use format: 254XXXXXXXXX');
    }

    if (!amount || amount <= 0) {
        return showError('Invalid amount');
    }

    try {
        btn.disabled = true;
        statusDiv.textContent = 'Initiating STK Push...';

        const payload = {
            invoice_id: currentInvoiceId,
            amount: amount,
            phone_number: phone
        };

        const resp = await fetch('/api/mpesa/stk-push', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });

        const data = await resp.json();

        if (resp.ok && data.success) {
            statusDiv.classList.remove('text-danger');
            statusDiv.classList.add('text-success');
            statusDiv.textContent = 'STK Push sent — check your phone and follow the prompt.';
            showSuccess(data.message || 'Check your phone for the M-Pesa prompt.');

            // Mark that STK push was initiated for this session
            mpesaInitiated = true;

            // Optionally keep button disabled briefly to avoid duplicate pushes
            setTimeout(() => {
                btn.disabled = false;
                statusDiv.textContent = '';
            }, 30000);
        } else {
            btn.disabled = false;
            statusDiv.classList.remove('text-success');
            statusDiv.classList.add('text-danger');
            statusDiv.textContent = data.error || 'Failed to initiate STK Push.';
            showError(data.error || 'Failed to initiate STK Push.');
        }

    } catch (err) {
        btn.disabled = false;
        statusDiv.classList.remove('text-success');
        statusDiv.classList.add('text-danger');
        statusDiv.textContent = 'Network error initiating STK Push.';
        console.error('STK Push error:', err);
        showError('Network error initiating STK Push.');
    }
}

// ============================================
// UTILITY FUNCTIONS
// ============================================

function showError(message) {
    console.error('⚠️', message);

    if (window.Utility360 && window.Utility360.showToast) {
        window.Utility360.showToast(message, 'danger');
    } else {
        alert('Error: ' + message);
    }

    return false;
}

function showSuccess(message) {
    console.log('✅', message);

    if (window.Utility360 && window.Utility360.showToast) {
        window.Utility360.showToast(message, 'success');
    } else {
        alert(message);
    }
}

function formatCurrency(amount) {
    return `KES ${parseFloat(amount).toFixed(2)}`;
}

// ============================================
// EXPORT FUNCTIONS TO GLOBAL SCOPE
// ============================================
window.openPaymentModal = openPaymentModal;
window.PaymentSystem = {
    openModal: openPaymentModal,
    formatCurrency: formatCurrency
};

console.log('💳 payment.js loaded successfully');