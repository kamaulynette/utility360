// ============================================
// UTILITY360 - ENHANCED JAVASCRIPT
// ============================================

// Initialize on page load
document.addEventListener('DOMContentLoaded', function() {
    console.log('Utility360 JavaScript Loaded');

    // Initialize password toggles
    initPasswordToggles();

    // Initialize form validations
    initFormValidations();

    // Initialize auto-dismiss alerts
    initAutoAlerts();

    // Initialize animations
    initAnimations();

    // Initialize active navigation
    initActiveNav();
});

// ============================================
// PASSWORD VISIBILITY - SHOW/HIDE
// ============================================
function initPasswordToggles() {
    // Find all password inputs
    const passwordInputs = document.querySelectorAll('input[type="password"]');

    passwordInputs.forEach(function(input, index) {
        // Skip if already wrapped
        if (input.parentElement.classList.contains('password-wrapper')) {
            return;
        }

        // Create wrapper - use form-group div with proper Bootstrap classes
        const wrapper = document.createElement('div');
        wrapper.className = 'password-wrapper';

        // Preserve any existing classes on the input
        const inputParent = input.parentElement;
        
        // Move wrapper into the right position
        input.parentNode.insertBefore(wrapper, input);
        wrapper.appendChild(input);

        // Ensure input has form-control class for proper styling
        if (!input.classList.contains('form-control')) {
            input.classList.add('form-control');
        }

        // Create show password button (icon + visible text)
        const showBtn = document.createElement('button');
        showBtn.type = 'button';
        showBtn.className = 'password-show-btn';
        showBtn.innerHTML = '<i class="fas fa-eye me-1"></i><span class="btn-text">Show</span>';
        showBtn.setAttribute('aria-label', 'Show password');
        showBtn.title = 'Show password';
        showBtn.tabIndex = -1; // Prevent tab focus

        // Prevent form submission on button click
        showBtn.addEventListener('mousedown', function(e) {
            e.preventDefault();
        });

        // Add click event
        showBtn.addEventListener('click', function(e) {
            e.preventDefault();
            togglePasswordVisibility(input, this);
        });

        // Append show password button INSIDE wrapper for proper positioning
        wrapper.appendChild(showBtn);

        // Add focus event listeners for better UX
        input.addEventListener('focus', function() {
            wrapper.style.borderColor = 'var(--primary-color)';
        });

        input.addEventListener('blur', function() {
            wrapper.style.borderColor = '';
        });
    });

    console.log(`Initialized ${passwordInputs.length} password fields`);
}

function togglePasswordVisibility(input, button) {
    const icon = button.querySelector('i');

    if (input.type === 'password') {
        input.type = 'text';
        icon.classList.remove('fa-eye');
        icon.classList.add('fa-eye-slash');
        button.setAttribute('aria-label', 'Hide password');
        button.title = 'Hide password';
        const text = button.querySelector('.btn-text');
        if (text) text.textContent = 'Hide';
    } else {
        input.type = 'password';
        icon.classList.remove('fa-eye-slash');
        icon.classList.add('fa-eye');
        button.setAttribute('aria-label', 'Show password');
        button.title = 'Show password';
        const text = button.querySelector('.btn-text');
        if (text) text.textContent = 'Show';
    }
    
    // Refocus the input after toggle
    input.focus();
}

// ============================================
// FORM VALIDATIONS
// ============================================
function initFormValidations() {
    // Password change form validation
    const changePasswordForm = document.getElementById('changePasswordForm');
    if (changePasswordForm) {
        changePasswordForm.addEventListener('submit', function(e) {
            const currentPassword = document.getElementById('currentPassword');
            const newPassword = document.getElementById('newPassword');
            const confirmPassword = document.getElementById('confirmPassword');

            // Clear previous errors
            clearFieldErrors([currentPassword, newPassword, confirmPassword]);

            let isValid = true;

            // Check if current password is filled
            if (!currentPassword || !currentPassword.value.trim()) {
                showFieldError(currentPassword, 'Current password is required');
                isValid = false;
            }

            // Check if new password is filled and meets requirements
            if (!newPassword || !newPassword.value.trim()) {
                showFieldError(newPassword, 'New password is required');
                isValid = false;
            } else if (newPassword.value.length < 6) {
                showFieldError(newPassword, 'Password must be at least 6 characters');
                isValid = false;
            }

            // Check if passwords match
            if (!confirmPassword || !confirmPassword.value.trim()) {
                showFieldError(confirmPassword, 'Please confirm your new password');
                isValid = false;
            } else if (newPassword && newPassword.value !== confirmPassword.value) {
                showFieldError(confirmPassword, 'Passwords do not match');
                isValid = false;
            }

            // Check if new password is different from current
            if (currentPassword && newPassword &&
                currentPassword.value === newPassword.value) {
                showFieldError(newPassword, 'New password must be different from current password');
                isValid = false;
            }

            if (!isValid) {
                e.preventDefault();
                return false;
            }
        });
    }

    // Profile update form validation
    const profileForm = document.querySelector('form[action*="tenant_profile"]');
    if (profileForm) {
        profileForm.addEventListener('submit', function(e) {
            const fullName = document.querySelector('input[name="full_name"]');
            const phone = document.querySelector('input[name="phone"]');

            let isValid = true;
            clearFieldErrors([fullName, phone]);

            if (!fullName.value.trim()) {
                showFieldError(fullName, 'Full name is required');
                isValid = false;
            }

            if (!phone.value.trim()) {
                showFieldError(phone, 'Phone number is required');
                isValid = false;
            }

            if (!isValid) {
                e.preventDefault();
                return false;
            }
        });
    }
}

function showFieldError(field, message) {
    if (!field) return;

    field.classList.add('is-invalid');

    // Remove existing error
    const existingError = field.parentElement.querySelector('.invalid-feedback');
    if (existingError) {
        existingError.remove();
    }

    // Create error message
    const errorDiv = document.createElement('div');
    errorDiv.className = 'invalid-feedback d-block';
    errorDiv.textContent = message;

    field.parentElement.appendChild(errorDiv);
}

function clearFieldErrors(fields) {
    fields.forEach(function(field) {
        if (field) {
            field.classList.remove('is-invalid');
            const error = field.parentElement.querySelector('.invalid-feedback');
            if (error) {
                error.remove();
            }
        }
    });
}

// ============================================
// AUTO-DISMISS ALERTS
// ============================================
function initAutoAlerts() {
    const alerts = document.querySelectorAll('.alert:not(.alert-permanent)');
    alerts.forEach(function(alert) {
        // Skip alerts with data-no-auto-dismiss
        if (alert.hasAttribute('data-no-auto-dismiss')) {
            return;
        }

        setTimeout(function() {
            alert.style.opacity = '0';
            alert.style.transform = 'translateY(-20px)';
            setTimeout(function() {
                alert.remove();
            }, 300);
        }, 5000);
    });
}

// ============================================
// ANIMATIONS
// ============================================
function initAnimations() {
    const cards = document.querySelectorAll('.card');
    cards.forEach(function(card, index) {
        card.style.animationDelay = `${index * 0.05}s`;
        card.classList.add('fade-in');
    });
}

// ============================================
// ACTIVE NAVIGATION
// ============================================
function initActiveNav() {
    const currentPath = window.location.pathname;
    const navLinks = document.querySelectorAll('.sidebar .nav-link, .navbar .nav-link');

    navLinks.forEach(function(link) {
        if (link.getAttribute('href') === currentPath) {
            link.classList.add('active');
        }
    });
}

// ============================================
// UTILITY FUNCTIONS
// ============================================

// Format currency
function formatCurrency(amount, currency = 'KES') {
    const number = parseFloat(amount);
    if (isNaN(number)) return `${currency} 0.00`;
    return `${currency} ${number.toFixed(2).replace(/\B(?=(\d{3})+(?!\d))/g, ',')}`;
}

// Format date
function formatDate(dateString) {
    const date = new Date(dateString);
    const options = { year: 'numeric', month: 'short', day: 'numeric' };
    return date.toLocaleDateString('en-US', options);
}

// Show toast notification
function showToast(message, type = 'info') {
    const toastContainer = getOrCreateToastContainer();

    const toast = document.createElement('div');
    toast.className = `toast align-items-center text-white bg-${type} border-0`;
    toast.setAttribute('role', 'alert');
    toast.innerHTML = `
        <div class="d-flex">
            <div class="toast-body">
                <i class="fas fa-${getToastIcon(type)} me-2"></i>
                ${message}
            </div>
            <button type="button" class="btn-close btn-close-white me-2 m-auto" 
                    data-bs-dismiss="toast"></button>
        </div>
    `;

    toastContainer.appendChild(toast);

    const bsToast = new bootstrap.Toast(toast, {
        autohide: true,
        delay: 3000
    });
    bsToast.show();

    toast.addEventListener('hidden.bs.toast', function() {
        toast.remove();
    });
}

function getOrCreateToastContainer() {
    let container = document.querySelector('.toast-container');
    if (!container) {
        container = document.createElement('div');
        container.className = 'toast-container position-fixed top-0 end-0 p-3';
        container.style.zIndex = '9999';
        document.body.appendChild(container);
    }
    return container;
}

function getToastIcon(type) {
    const icons = {
        'success': 'check-circle',
        'danger': 'exclamation-circle',
        'warning': 'exclamation-triangle',
        'info': 'info-circle'
    };
    return icons[type] || 'info-circle';
}

// Show loading state on button
function showButtonLoading(button, loadingText = 'Processing...') {
    if (typeof button === 'string') {
        button = document.getElementById(button);
    }

    if (!button) return;

    button.disabled = true;
    button.setAttribute('data-original-text', button.innerHTML);
    button.innerHTML = `
        <span class="spinner-border spinner-border-sm me-2" role="status" aria-hidden="true"></span>
        ${loadingText}
    `;
}

function hideButtonLoading(button) {
    if (typeof button === 'string') {
        button = document.getElementById(button);
    }

    if (!button) return;

    button.disabled = false;
    const originalText = button.getAttribute('data-original-text');
    if (originalText) {
        button.innerHTML = originalText;
        button.removeAttribute('data-original-text');
    }
}

// Debounce function
function debounce(func, wait) {
    let timeout;
    return function executedFunction(...args) {
        const later = () => {
            clearTimeout(timeout);
            func(...args);
        };
        clearTimeout(timeout);
        timeout = setTimeout(later, wait);
    };
}

// Confirm action
function confirmAction(message, onConfirm, onCancel) {
    if (confirm(message)) {
        if (onConfirm) onConfirm();
        return true;
    } else {
        if (onCancel) onCancel();
        return false;
    }
}

// Export functions to global scope
window.Utility360 = {
    formatCurrency,
    formatDate,
    showToast,
    showButtonLoading,
    hideButtonLoading,
    debounce,
    confirmAction,
    initPasswordToggles
};