from django.db import models
from django.contrib.auth.models import User
from store.models import Product, ProductVariant

SIZE_CHOICES = [
    ('XS', 'XS'),
    ('S', 'S'),
    ('M', 'M'),
    ('L', 'L'),
    ('XL', 'XL'),
    ('XXL', 'XXL'),
    ('OS', 'One Size'),
]


class Cart(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='cart_items')
    product = models.ForeignKey(Product, on_delete=models.CASCADE)
    variant = models.ForeignKey(ProductVariant, on_delete=models.SET_NULL, null=True, blank=True)
    quantity = models.IntegerField(default=1)
    size = models.CharField(max_length=5, choices=SIZE_CHOICES, default='M')
    color = models.CharField(max_length=50, blank=True, default='')

    def __str__(self):
        color_part = f" / {self.color}" if self.color else ""
        return f"{self.user.username} - {self.product.name} ({self.size}{color_part})"

    def unit_price(self):
        return self.product.effective_price

    def total_price(self):
        return self.unit_price() * self.quantity

    def max_stock(self):
        if self.variant is not None:
            return self.variant.stock if self.variant.is_active else 0
        return self.product.available_stock_for(self.size, self.color)
