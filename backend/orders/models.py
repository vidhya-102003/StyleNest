from decimal import Decimal
from django.db import models
from django.contrib.auth.models import User
from django.utils import timezone
from store.models import Product, ProductVariant


class Coupon(models.Model):
    DISCOUNT_TYPE_CHOICES = [
        ('percent', 'Percentage (%)'),
        ('fixed', 'Fixed Amount (₹)'),
    ]

    code = models.CharField(max_length=40, unique=True)
    description = models.CharField(max_length=150, blank=True, default='')
    discount_type = models.CharField(max_length=10, choices=DISCOUNT_TYPE_CHOICES, default='percent')
    discount_value = models.DecimalField(max_digits=10, decimal_places=2)
    min_order_amount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'))
    max_discount_amount = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    usage_limit = models.PositiveIntegerField(null=True, blank=True, help_text='Leave blank for unlimited uses.')
    times_used = models.PositiveIntegerField(default=0)
    first_order_only = models.BooleanField(default=False)
    valid_from = models.DateTimeField(null=True, blank=True)
    valid_until = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def save(self, *args, **kwargs):
        self.code = (self.code or '').strip().upper()
        super().save(*args, **kwargs)

    def __str__(self):
        if self.discount_type == 'percent':
            return f"{self.code} ({self.discount_value:g}% OFF)"
        return f"{self.code} (₹{self.discount_value:g} OFF)"

    def calculate_discount(self, subtotal):
        subtotal = Decimal(str(subtotal))
        if subtotal <= 0:
            return Decimal('0.00')
        if self.discount_type == 'percent':
            discount = (subtotal * self.discount_value) / Decimal('100')
            if self.max_discount_amount is not None:
                discount = min(discount, self.max_discount_amount)
        else:
            discount = self.discount_value
        return min(discount, subtotal).quantize(Decimal('0.01'))

    def validate_for(self, subtotal, user=None):
        """Return (is_valid, error_message)."""
        now = timezone.now()
        if not self.is_active:
            return False, "This promo code is no longer active."
        if self.valid_from and now < self.valid_from:
            return False, "This promo code is not active yet."
        if self.valid_until and now > self.valid_until:
            return False, "This promo code has expired."
        if self.usage_limit is not None and self.times_used >= self.usage_limit:
            return False, "This promo code has reached its usage limit."
        if Decimal(str(subtotal)) < self.min_order_amount:
            return False, f"Minimum order of ₹{int(self.min_order_amount)} required for {self.code}."
        if self.first_order_only and user and user.is_authenticated:
            if Order.objects.filter(user=user).exclude(status='cancelled').exists():
                return False, f"{self.code} is valid on your first order only."
        return True, None


class Order(models.Model):
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('processing', 'Processing'),
        ('shipped', 'Shipped'),
        ('delivered', 'Delivered'),
        ('cancelled', 'Cancelled'),
        ('return_requested', 'Return Requested'),
        ('returned', 'Returned'),
    ]

    REFUND_STATUS_CHOICES = [
        ('none', 'None'),
        ('pending', 'Pending'),
        ('refunded', 'Refunded'),
        ('failed', 'Failed'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='orders')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    subtotal = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'))
    discount_amount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'))
    shipping_fee = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'))
    total_price = models.DecimalField(max_digits=10, decimal_places=2)
    coupon = models.ForeignKey(Coupon, on_delete=models.SET_NULL, null=True, blank=True, related_name='orders')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')

    # Shipping Info
    address = models.TextField()
    phone = models.CharField(max_length=20)
    payment_method = models.CharField(max_length=50, default='Cash on Delivery')

    # Razorpay Payment Tracking
    paid = models.BooleanField(default=False)
    razorpay_order_id = models.CharField(max_length=100, null=True, blank=True)
    razorpay_payment_id = models.CharField(max_length=100, null=True, blank=True)
    razorpay_signature = models.CharField(max_length=200, null=True, blank=True)

    # Fulfillment, Tracking, Cancellation & Returns
    tracking_number = models.CharField(max_length=100, blank=True, default='')
    shipped_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.TextField(blank=True, default='')
    return_reason = models.TextField(blank=True, default='')
    refund_status = models.CharField(max_length=20, choices=REFUND_STATUS_CHOICES, default='none')
    razorpay_refund_id = models.CharField(max_length=100, null=True, blank=True)

    def __str__(self):
        return f"Order #{self.pk} by {self.user.username}"

    @property
    def can_cancel(self):
        return self.status in ('pending', 'processing')

    @property
    def can_return(self):
        return self.status == 'delivered'

    @property
    def tracking_step(self):
        step_map = {
            'pending': 1,
            'processing': 2,
            'shipped': 3,
            'delivered': 4,
            'return_requested': 4,
            'returned': 4,
            'cancelled': 0,
        }
        return step_map.get(self.status, 1)


class OrderItem(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='items')
    product = models.ForeignKey(Product, on_delete=models.CASCADE)
    variant = models.ForeignKey(ProductVariant, on_delete=models.SET_NULL, null=True, blank=True)
    quantity = models.IntegerField()
    price = models.DecimalField(max_digits=10, decimal_places=2)
    size = models.CharField(max_length=10, null=True, blank=True)
    color = models.CharField(max_length=50, blank=True, default='')

    def __str__(self):
        color_part = f" / {self.color}" if self.color else ""
        return f"{self.product.name} x {self.quantity} ({self.size}{color_part})"

    def subtotal(self):
        return self.price * self.quantity
