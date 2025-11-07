import { showError, clearError, showLoading, hideLoading, debounce } from './ui_helpers.js';

const paymentForm = document.getElementById('payment-form');
const cardNumberInput = document.getElementById('card-number');
const cardExpiryInput = document.getElementById('card-expiry');
const cardCvcInput = document.getElementById('card-cvc');
const cardHolderInput = document.getElementById('card-holder');
const paymentMethodSelect = document.getElementById('payment-method');
const amountInput = document.getElementById('payment-amount');
const submitButton = document.getElementById('submit-payment');

const API_ENDPOINT = '/api/payments/process';

const PaymentStatus = {
  PENDING: 'pending',
  COMPLETED: 'completed',
  FAILED: 'failed',
};

const PaymentMethod = {
  CREDIT_CARD: 'credit_card',
  DEBIT_CARD: 'debit_card',
  PAYPAL: 'paypal',
  APPLE_PAY: 'apple_pay',
  GOOGLE_PAY: 'google_pay',
};

function luhnCheck(cardNumber) {
  // Validate card number using Luhn algorithm
  let sum = 0;
  let shouldDouble = false;
  for (let i = cardNumber.length - 1; i >= 0; i--) {
    let digit = parseInt(cardNumber.charAt(i), 10);
    if (shouldDouble) {
      digit *= 2;
      if (digit > 9) digit -= 9;
    }
    sum += digit;
    shouldDouble = !shouldDouble;
  }
  return sum % 10 === 0;
}

function validateCardNumber(number) {
  const sanitized = number.replace(/\s+/g, '');
  if (!/^\d{13,19}$/.test(sanitized)) return false;
  return luhnCheck(sanitized);
}

function validateExpiryDate(expiry) {
  // Accept MM/YY or MM/YYYY
  const match = expiry.match(/^(0[1-9]|1[0-2])\/(\d{2}|\d{4})$/);
  if (!match) return false;
  let month = parseInt(match[1], 10);
  let year = parseInt(match[2], 10);
  if (year < 100) {
    year += 2000;
  }
  const now = new Date();
  const expiryDate = new Date(year, month - 1, 1);
  // Expiry is valid if expiryDate is this month or later
  return expiryDate >= new Date(now.getFullYear(), now.getMonth(), 1);
}

function validateCVC(cvc) {
  return /^\d{3,4}$/.test(cvc);
}

function validateCardHolder(name) {
  return typeof name === 'string' && name.trim().length >= 2;
}

function validateAmount(amount) {
  const num = parseFloat(amount);
  return !isNaN(num) && num > 0;
}

function validatePaymentMethod(method) {
  return Object.values(PaymentMethod).includes(method);
}

function clearAllErrors() {
  clearError(cardNumberInput);
  clearError(cardExpiryInput);
  clearError(cardCvcInput);
  clearError(cardHolderInput);
  clearError(amountInput);
  clearError(paymentMethodSelect);
}

function validateForm() {
  clearAllErrors();
  let valid = true;

  if (!validatePaymentMethod(paymentMethodSelect.value)) {
    showError(paymentMethodSelect, 'Please select a valid payment method.');
    valid = false;
  }

  if (!validateAmount(amountInput.value)) {
    showError(amountInput, 'Please enter a valid amount greater than zero.');
    valid = false;
  }

  if (
    paymentMethodSelect.value === PaymentMethod.CREDIT_CARD ||
    paymentMethodSelect.value === PaymentMethod.DEBIT_CARD
  ) {
    if (!validateCardNumber(cardNumberInput.value)) {
      showError(cardNumberInput, 'Invalid card number.');
      valid = false;
    }
    if (!validateExpiryDate(cardExpiryInput.value)) {
      showError(cardExpiryInput, 'Invalid expiry date.');
      valid = false;
    }
    if (!validateCVC(cardCvcInput.value)) {
      showError(cardCvcInput, 'Invalid CVC code.');
      valid = false;
    }
    if (!validateCardHolder(cardHolderInput.value)) {
      showError(cardHolderInput, 'Cardholder name is required.');
      valid = false;
    }
  }

  return valid;
}

function buildPaymentPayload() {
  const method = paymentMethodSelect.value;
  const payload = {
    amount: parseFloat(amountInput.value),
    method,
  };

  if (method === PaymentMethod.CREDIT_CARD || method === PaymentMethod.DEBIT_CARD) {
    payload.card = {
      number: cardNumberInput.value.replace(/\s+/g, ''),
      expiry: cardExpiryInput.value,
      cvc: cardCvcInput.value,
      holder: cardHolderInput.value.trim(),
    };
  }

  return payload;
}

async function processPayment(payload) {
  showLoading(submitButton);
  try {
    const response = await fetch(API_ENDPOINT, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(payload),
      credentials: 'include',
    });

    if (!response.ok) {
      const errorData = await response.json().catch(() => ({}));
      const message = errorData.message || 'Payment processing failed. Please try again.';
      throw new Error(message);
    }

    const data = await response.json();
    return data;
  } catch (error) {
    throw error;
  } finally {
    hideLoading(submitButton);
  }
}

function resetForm() {
  paymentForm.reset();
  clearAllErrors();
}

function toggleCardFieldsVisibility() {
  const cardFields = document.querySelectorAll('.card-field');
  if (
    paymentMethodSelect.value === PaymentMethod.CREDIT_CARD ||
    paymentMethodSelect.value === PaymentMethod.DEBIT_CARD
  ) {
    cardFields.forEach((el) => el.removeAttribute('hidden'));
  } else {
    cardFields.forEach((el) => el.setAttribute('hidden', 'true'));
    clearError(cardNumberInput);
    clearError(cardExpiryInput);
    clearError(cardCvcInput);
    clearError(cardHolderInput);
  }
}

async function onSubmit(event) {
  event.preventDefault();
  clearAllErrors();

  if (!validateForm()) {
    return;
  }

  const payload = buildPaymentPayload();

  try {
    const result = await processPayment(payload);
    if (result.status === PaymentStatus.COMPLETED) {
      alert('Payment successful! Thank you for your payment.');
      resetForm();
      // Optionally trigger event or callback for payment success
      document.dispatchEvent(new CustomEvent('paymentSuccess', { detail: result }));
    } else if (result.status === PaymentStatus.PENDING) {
      alert('Payment is pending. You will be notified once it is completed.');
      document.dispatchEvent(new CustomEvent('paymentPending', { detail: result }));
    } else {
      alert('Payment failed. Please try again or use a different payment method.');
      document.dispatchEvent(new CustomEvent('paymentFailed', { detail: result }));
    }
  } catch (error) {
    showError(submitButton, error.message || 'An unexpected error occurred during payment.');
  }
}

function initPaymentForm() {
  if (!paymentForm) return;

  paymentMethodSelect.addEventListener('change', toggleCardFieldsVisibility);
  toggleCardFieldsVisibility();

  // Debounce validation on inputs for better UX
  const debouncedValidate = debounce(() => {
    clearAllErrors();
    validateForm();
  }, 300);

  [cardNumberInput, cardExpiryInput, cardCvcInput, cardHolderInput, amountInput].forEach((input) => {
    if (input) input.addEventListener('input', debouncedValidate);
  });

  paymentForm.addEventListener('submit', onSubmit);
}

document.addEventListener('DOMContentLoaded', initPaymentForm);

export {
  validateCardNumber,
  validateExpiryDate,
  validateCVC,
  validateCardHolder,
  validateAmount,
  validatePaymentMethod,
  processPayment,
  PaymentStatus,
  PaymentMethod,
};