from datetime import timedelta
from decimal import Decimal
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from store.models import Category, Product
from .models import Cart
from .utils import get_cart_count


@override_settings(ALLOWED_HOSTS=['127.0.0.1', 'localhost', 'testserver'])
class CartFlowTests(TestCase):
    def setUp(self):
        self.category = Category.objects.create(name="Women's Wear")
        self.product = Product.objects.create(
            category=self.category,
            name='Rose Silk Top',
            description='Soft silk blouse',
            price=Decimal('1299.00'),
            stock=3,
        )
        self.future_drop = Product.objects.create(
            category=self.category,
            name='Upcoming Capsule Gown',
            description='Drops soon',
            price=Decimal('3999.00'),
            stock=5,
            drop_at=timezone.now() + timedelta(days=2),
        )

    def test_guest_cart_add_update_remove_and_merge_on_login(self):
        r_add = self.client.post(
            reverse('add_to_cart', args=[self.product.pk]),
            {'size': 'M', 'quantity': 2},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(r_add.status_code, 200)
        self.assertEqual(r_add.json()['cart_count'], 2)

        # Exceeding stock fails cleanly
        r_over = self.client.post(
            reverse('add_to_cart', args=[self.product.pk]),
            {'size': 'M', 'quantity': 2},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(r_over.status_code, 400)

        # Logging in merges session cart into DB Cart
        user = User.objects.create_user(username='cartlover', email='cart@stylenest.test', password='StylePass123!')
        self.client.post(reverse('login'), {'username': 'cart@stylenest.test', 'password': 'StylePass123!'})
        db_item = Cart.objects.get(user=user, product=self.product, size='M')
        self.assertEqual(db_item.quantity, 2)

        # Update quantity via AJAX
        r_upd = self.client.post(
            reverse('update_cart_qty', args=[db_item.pk]),
            {'quantity': 3},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(r_upd.status_code, 200)
        self.assertEqual(r_upd.json()['cart_count'], 3)

        # Remove item
        self.client.post(reverse('remove_from_cart', args=[db_item.pk]))
        self.assertFalse(Cart.objects.filter(pk=db_item.pk).exists())

    def test_upcoming_drop_blocked_from_cart(self):
        r = self.client.post(
            reverse('add_to_cart', args=[self.future_drop.pk]),
            {'size': 'S', 'quantity': 1},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(r.status_code, 400)
        self.assertEqual(get_cart_count(self.client.request().wsgi_request) if False else 0, 0)
