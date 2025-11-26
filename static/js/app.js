// ===================================
// UTILITY360 - Consolidated JavaScript
// ===================================

const U360 = {
    // ===================================
    // CORE UTILITIES
    // ===================================
    utils: {
        // Show Bootstrap modal
        showModal(modalId) {
            const modal = new bootstrap.Modal(document.getElementById(modalId));
            modal.show();
        },

        // Hide Bootstrap modal
        hideModal(modalId) {
            const modalEl = document.getElementById(modalId);
            if (modalEl) {
                const modal = bootstrap.Modal.getInstance(modalEl);
                if (modal) modal.hide();
            }
        },

        // Format currency
        formatCurrency(amount) {
            return `KES ${parseFloat(amount).toFixed(2)}`;
        },

        // Confirm action
        confirm(message) {
            return window.confirm(message);
        },

        // Auto-dismiss alerts
        autoDismissAlerts(delay = 5000) {
            setTimeout(() => {
                document.querySelectorAll('.alert').forEach(alert => {
                    const bsAlert = bootstrap.Alert.getInstance(alert) || new bootstrap.Alert(alert);
                    bsAlert.close();
                });
            }, delay);
        }
    },

    // ===================================
    // FORM HANDLERS
    // ===================================
    forms: {
        // Character counter
        initCharCounter(textareaId, counterId) {
            const textarea = document.getElementById(textareaId);
            const counter = document.getElementById(counterId);

            if (textarea && counter) {
                textarea.addEventListener('input', () => {
                    counter.textContent = textarea.value.length;
                });
            }
        },

        // Checkbox group select/deselect
        initCheckboxGroup(checkboxClass, selectAllBtnId, deselectAllBtnId, counterId = null) {
            const checkboxes = document.querySelectorAll(`.${checkboxClass}`);

            const updateCount = () => {
                if (counterId) {
                    const count = document.querySelectorAll(`.${checkboxClass}:checked`).length;
                    document.getElementById(counterId).textContent = count;
                }
            };

            // Select all
            if (selectAllBtnId) {
                document.getElementById(selectAllBtnId)?.addEventListener('click', () => {
                    checkboxes.forEach(cb => {
                        if (!cb.disabled) cb.checked = true;
                    });
                    updateCount();
                });
            }

            // Deselect all
            if (deselectAllBtnId) {
                document.getElementById(deselectAllBtnId)?.addEventListener('click', () => {
                    checkboxes.forEach(cb => cb.checked = false);
                    updateCount();
                });
            }

            // Update count on change
            checkboxes.forEach(cb => {
                cb.addEventListener('change', updateCount);
            });

            updateCount();
        },

        // Form submission with loading state
        handleSubmitWithLoading(formId, buttonId, loadingText = 'Processing...') {
            const form = document.getElementById(formId);
            const button = document.getElementById(buttonId);

            if (form && button) {
                form.addEventListener('submit', (e) => {
                    button.disabled = true;
                    button.innerHTML = `<span class="spinner-border spinner-border-sm me-2"></span>${loadingText}`;
                });
            }
        }
    },

    // ===================================
    // INVOICE MANAGEMENT
    // ===================================
    invoices: {
        // Preview consumption calculation
        initConsumptionPreview(currentReadingId, lastReading, consumptionDisplayId) {
            const input = document.getElementById(currentReadingId);
            const display = document.getElementById(consumptionDisplayId);

            if (input && display) {
                input.addEventListener('input', () => {
                    const currentReading = parseFloat(input.value) || 0;
                    const consumption = currentReading - lastReading;

                    if (consumption >= 0) {
                        display.textContent = `${consumption.toFixed(2)} units`;
                        display.parentElement.style.display = 'block';
                    } else {
                        display.parentElement.style.display = 'none';
                    }
                });
            }
        }
    },

    // ===================================
    // PAYMENT HANDLING
    // ===================================
    payments: {
        // Initialize payment form
        initPaymentForm(formId) {
            const form = document.getElementById(formId);
            if (!form) return;

            form.addEventListener('submit', async (e) => {
                e.preventDefault();

                const formData = new FormData(form);
                const submitBtn = form.querySelector('button[type="submit"]');
                const originalText = submitBtn.innerHTML;

                try {
                    submitBtn.disabled = true;
                    submitBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-2"></span>Processing...';

                    const response = await fetch(form.action, {
                        method: 'POST',
                        body: formData
                    });

                    const result = await response.json();

                    if (result.success) {
                        alert(result.message || 'Payment submitted successfully!');
                        window.location.reload();
                    } else {
                        alert(result.message || 'Payment failed. Please try again.');
                        submitBtn.disabled = false;
                        submitBtn.innerHTML = originalText;
                    }
                } catch (error) {
                    console.error('Payment error:', error);
                    alert('An error occurred. Please try again.');
                    submitBtn.disabled = false;
                    submitBtn.innerHTML = originalText;
                }
            });
        },

        // Verification modal
        showVerifyModal(paymentId, tenantName, amount) {
            document.getElementById('verifyDetails').innerHTML = `
                <ul class="list-unstyled">
                    <li><strong>Tenant:</strong> ${tenantName}</li>
                    <li><strong>Amount:</strong> ${U360.utils.formatCurrency(amount)}</li>
                </ul>
            `;
            document.getElementById('verifyForm').action = `/admin/payments/verify/${paymentId}`;
            U360.utils.showModal('verifyModal');
        }
    },

    // ===================================
    // METER MANAGEMENT
    // ===================================
    meters: {
        // Show meter reset modal
        showResetModal(meterId, meterNumber, currentReading, tenantName) {
            document.getElementById('meterResetDetails').innerHTML = `
                <ul class="list-unstyled">
                    <li><strong>Meter Number:</strong> ${meterNumber}</li>
                    <li><strong>Current Reading:</strong> ${currentReading}</li>
                    <li><strong>Tenant:</strong> ${tenantName}</li>
                </ul>
            `;
            document.getElementById('resetMeterForm').action = `/admin/meters/reset/${meterId}`;
            U360.utils.showModal('resetMeterModal');
        },

        // Initialize meter selection with reading info
        initMeterSelect(selectId, meterInfoId, lastReadingId, meterTypeId) {
            const select = document.getElementById(selectId);
            const infoDiv = document.getElementById(meterInfoId);

            if (select && infoDiv) {
                select.addEventListener('change', function() {
                    const selectedOption = this.options[this.selectedIndex];
                    const lastReading = selectedOption.dataset.lastReading || 0;
                    const meterType = selectedOption.dataset.type || '-';

                    if (this.value) {
                        infoDiv.style.display = 'block';
                        document.getElementById(lastReadingId).textContent = lastReading;
                        document.getElementById(meterTypeId).textContent = meterType;

                        // Set minimum value for current reading
                        const currentReadingInput = document.querySelector('input[name="current_reading"]');
                        if (currentReadingInput) {
                            currentReadingInput.min = lastReading;
                        }
                    } else {
                        infoDiv.style.display = 'none';
                    }
                });
            }
        }
    },

    // ===================================
    // PROPERTY & TENANT MANAGEMENT
    // ===================================
    properties: {
        // Load available units for property
        async loadAvailableUnits(propertyId, unitSelectId) {
            const unitSelect = document.getElementById(unitSelectId);
            if (!unitSelect) return;

            unitSelect.innerHTML = '<option value="">Loading units...</option>';

            try {
                const response = await fetch(`/api/available-units/${propertyId}`);
                const data = await response.json();

                if (data.success && data.units.length > 0) {
                    unitSelect.innerHTML = '<option value="">Select unit...</option>';
                    data.units.forEach(unit => {
                        unitSelect.innerHTML += `<option value="${unit.unit_number}">${unit.unit_number}</option>`;
                    });
                } else {
                    unitSelect.innerHTML = '<option value="">No vacant units available</option>';
                }
            } catch (error) {
                console.error('Error loading units:', error);
                unitSelect.innerHTML = '<option value="">Error loading units</option>';
            }
        },

        // Initialize property selector with unit loading
        initPropertySelector(propertySelectId, unitSelectId) {
            const propertySelect = document.getElementById(propertySelectId);

            if (propertySelect) {
                propertySelect.addEventListener('change', function() {
                    if (this.value) {
                        U360.properties.loadAvailableUnits(this.value, unitSelectId);
                    } else {
                        document.getElementById(unitSelectId).innerHTML = '<option value="">Select property first</option>';
                    }
                });
            }
        }
    },

    // ===================================
    // NOTICES
    // ===================================
    notices: {
        // Update recipient options display
        updateRecipientOptions(recipientTypeId, propertySelectionId, tenantSelectionId, propertySelectId) {
            const type = document.getElementById(recipientTypeId).value;
            const propertyDiv = document.getElementById(propertySelectionId);
            const tenantDiv = document.getElementById(tenantSelectionId);
            const propertySelect = document.getElementById(propertySelectId);

            // Hide all first
            propertyDiv.style.display = 'none';
            tenantDiv.style.display = 'none';
            propertySelect.required = false;

            // Show relevant section
            if (type === 'property') {
                propertyDiv.style.display = 'block';
                propertySelect.required = true;
            } else if (type === 'selected') {
                tenantDiv.style.display = 'block';
            }
        },

        // Use notice template
        useTemplate(type, templates) {
            const template = templates[type];
            if (template) {
                document.getElementById('title').value = template.title;
                document.getElementById('message').value = template.message;
                document.getElementById('priority').value = template.priority;

                // Update character count if exists
                const charCount = document.getElementById('charCount');
                if (charCount) {
                    charCount.textContent = template.message.length;
                }
            }
        },

        // Update unread notices badge
        async updateNoticesBadge(badgeId) {
            try {
                const response = await fetch('/tenant/notices/unread-count');
                const data = await response.json();

                const badge = document.getElementById(badgeId);
                if (badge && data.count !== undefined) {
                    badge.textContent = data.count;
                    badge.style.display = data.count > 0 ? 'inline' : 'none';
                }
            } catch (error) {
                console.error('Error fetching notice count:', error);
            }
        },

        // Mark notice as read
        async markAsRead(notificationId) {
            try {
                await fetch(`/tenant/notices/${notificationId}/read`, {
                    method: 'POST'
                });
            } catch (error) {
                console.error('Error marking notice as read:', error);
            }
        }
    },

    // ===================================
    // RATE CALCULATOR
    // ===================================
    rates: {
        calculateCost(consumptionInputId, rateSelectId, resultDivId) {
            const consumption = parseFloat(document.getElementById(consumptionInputId).value);
            const rate = parseFloat(document.getElementById(rateSelectId).value);
            const resultDiv = document.getElementById(resultDivId);

            if (isNaN(consumption) || consumption <= 0) {
                resultDiv.innerHTML = '<div class="alert alert-warning">Please enter valid consumption</div>';
                return;
            }

            const subtotal = consumption * rate;
            const tax = subtotal * 0.16;
            const total = subtotal + tax;

            resultDiv.innerHTML = `
                <div class="alert alert-success">
                    <h6>Calculation Results:</h6>
                    <table class="table table-sm mb-0">
                        <tr>
                            <td>Consumption:</td>
                            <td class="text-end"><strong>${consumption.toFixed(2)} units</strong></td>
                        </tr>
                        <tr>
                            <td>Rate:</td>
                            <td class="text-end">KES ${rate.toFixed(2)}/unit</td>
                        </tr>
                        <tr>
                            <td>Subtotal:</td>
                            <td class="text-end">KES ${subtotal.toFixed(2)}</td>
                        </tr>
                        <tr>
                            <td>Tax (16%):</td>
                            <td class="text-end">KES ${tax.toFixed(2)}</td>
                        </tr>
                        <tr class="table-active">
                            <td><strong>Total:</strong></td>
                            <td class="text-end"><strong>KES ${total.toFixed(2)}</strong></td>
                        </tr>
                    </table>
                </div>
            `;
        }
    },

    // ===================================
    // INITIALIZATION
    // ===================================
    init() {
        // Auto-dismiss alerts
        this.utils.autoDismissAlerts();

        // Initialize mobile sidebar toggle
        const sidebarToggle = document.getElementById('sidebarToggle');
        const sidebar = document.getElementById('sidebar');

        if (sidebarToggle && sidebar) {
            sidebarToggle.addEventListener('click', () => {
                sidebar.classList.toggle('show');
            });
        }
    }
};

// Initialize on DOM ready
document.addEventListener('DOMContentLoaded', () => {
    U360.init();
});

// Make U360 globally available
window.U360 = U360;