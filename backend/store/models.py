from django.db import models
from django.contrib.auth.models import User
from django.utils import timezone


class Category(models.Model):
    name = models.CharField(max_length=200)

    class Meta:
        verbose_name_plural = "Categories"

    def __str__(self):
        return self.name


class Product(models.Model):
    AVAILABLE_SIZES = ['XS', 'S', 'M', 'L', 'XL', 'XXL']

    category = models.ForeignKey(Category, on_delete=models.CASCADE)
    name = models.CharField(max_length=200)
    description = models.TextField()
    price = models.DecimalField(max_digits=10, decimal_places=2)
    discount_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    image = models.ImageField(upload_to='products/', blank=True)
    stock = models.IntegerField(default=0)
    is_featured = models.BooleanField(default=False)
    drop_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text='Optional launch timestamp for upcoming drops countdown.',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name

    @property
    def on_sale(self):
        if self.discount_price and self.discount_price < self.price:
            return True
        return False

    @property
    def effective_price(self):
        if self.on_sale:
            return self.discount_price
        return self.price

    @property
    def is_upcoming_drop(self):
        return bool(self.drop_at and self.drop_at > timezone.now())

    def has_variants(self):
        return self.variants.filter(is_active=True).exists()

    @property
    def total_stock(self):
        active_variants = self.variants.filter(is_active=True)
        if active_variants.exists():
            return sum(v.stock for v in active_variants)
        return self.stock

    def get_variant(self, size, color=''):
        qs = self.variants.filter(is_active=True, size=size)
        if color:
            variant = qs.filter(color__iexact=color).first()
            if variant:
                return variant
        return qs.first()

    def available_stock_for(self, size, color=''):
        if self.has_variants():
            variant = self.get_variant(size, color)
            return variant.stock if variant else 0
        return self.stock

    def average_rating(self):
        reviews = self.reviews.all()
        if not reviews:
            return 0
        return sum(r.rating for r in reviews) / len(reviews)

    def fit_summary(self):
        """Return fit consensus breakdown across reviews that included fit feedback."""
        qs = self.reviews.exclude(fit_feedback='')
        total = qs.count()
        if total == 0:
            return None
        counts = {
            'runs_small': qs.filter(fit_feedback='runs_small').count(),
            'true_to_size': qs.filter(fit_feedback='true_to_size').count(),
            'runs_large': qs.filter(fit_feedback='runs_large').count(),
        }
        return {
            'total': total,
            'runs_small_pct': round(counts['runs_small'] * 100 / total),
            'true_to_size_pct': round(counts['true_to_size'] * 100 / total),
            'runs_large_pct': round(counts['runs_large'] * 100 / total),
        }


class ProductImage(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='gallery_images')
    image = models.ImageField(upload_to='products/gallery/')
    color = models.CharField(
        max_length=50,
        blank=True,
        default='',
        help_text='Optional color name to auto-switch gallery when swatch is clicked.',
    )
    alt_text = models.CharField(max_length=150, blank=True, default='')
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['sort_order', 'id']

    def __str__(self):
        color_part = f" [{self.color}]" if self.color else ""
        return f"{self.product.name} image #{self.pk}{color_part}"


class ProductVariant(models.Model):
    SIZE_CHOICES = [
        ('XS', 'XS'),
        ('S', 'S'),
        ('M', 'M'),
        ('L', 'L'),
        ('XL', 'XL'),
        ('XXL', 'XXL'),
        ('OS', 'One Size'),
    ]

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='variants')
    size = models.CharField(max_length=5, choices=SIZE_CHOICES)
    color = models.CharField(max_length=50, blank=True, default='')
    sku = models.CharField(max_length=64, blank=True, default='')
    stock = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        unique_together = ('product', 'size', 'color')
        ordering = ['product', 'size', 'color']

    def __str__(self):
        color_part = f" / {self.color}" if self.color else ""
        return f"{self.product.name} ({self.size}{color_part}) - {self.stock} in stock"


class Wishlist(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='wishlist')
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='wishlisted_by')
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'product')

    def __str__(self):
        return f"{self.user.username} ❤ {self.product.name}"


class Review(models.Model):
    FIT_CHOICES = [
        ('', 'Not specified'),
        ('runs_small', 'Runs Small'),
        ('true_to_size', 'True to Size'),
        ('runs_large', 'Runs Large'),
    ]

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='reviews')
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    rating = models.IntegerField(choices=[(i, i) for i in range(1, 6)])
    comment = models.TextField()
    fit_feedback = models.CharField(max_length=20, choices=FIT_CHOICES, blank=True, default='')
    image = models.ImageField(upload_to='reviews/', null=True, blank=True)
    is_verified_buyer = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.user.username} - {self.product.name} - {self.rating}★"


class BackInStockAlert(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='stock_alerts')
    variant = models.ForeignKey(ProductVariant, on_delete=models.SET_NULL, null=True, blank=True)
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    email = models.EmailField()
    notified = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        variant_str = f" ({self.variant.size}{'/' + self.variant.color if self.variant.color else ''})" if self.variant else ""
        return f"{self.email} -> {self.product.name}{variant_str}"
