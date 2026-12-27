from decimal import Decimal
import hashlib
import hmac
import json
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from cart.models import Cart
from store.models import Category, Product
from .models import Coupon, Order
from .pricing import compute_cart_pricing


@override_settings(
    ALLOWED_HOSTS=['127.0.0.1', 'localhost', 'testserver'],
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    RAZORPAY_WEBHOOK_SECRET='test_webhook_secret',
)
class OrderCouponAndPaymentTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='buyer', email='buyer@stylenest.test', password='StylePass123!')
        self.category = Category.objects.create(name="Women's Wear")
        self.dress = Product.objects.create(
            category=self.category,
            name='Wine Velvet Dress',
            description='Evening dress',
            price=Decimal('1200.00'),
            stock=4,
        )
        self.coupon = Coupon.objects.create(
            code='WELCOME10',
            discount_type='percent',
            discount_value=Decimal('10.00'),
            min_order_amount=Decimal('500.00'),
            is_active=True,
        )

    def test_coupon_and_shipping_pricing(self):
        ok, err = self.coupon.validate_for(Decimal('1200.00'), user=self.user)
        self.assertTrue(ok)
        self.assertIsNone(err)
        self.assertEqual(self.coupon.calculate_discount(Decimal('1200.00')), Decimal('120.00'))

        # Below ₹999 threshold adds ₹99 shipping
        Cart.objects.create(user=self.user, product=self.dress, quantity=1, size='M')
        self.client.force_login(self.user)
        self.client.post(reverse('apply_coupon'), {'code': 'WELCOME10'})
        pricing = compute_cart_pricing(self.client.get(reverse('cart_detail')).wsgi_request, Decimal('1200.00'), user=self.user)
        self.assertEqual(pricing['discount_amount'], Decimal('120.00'))
        self.assertEqual(pricing['shipping_fee'], Decimal('0.00'))
        self.assertEqual(pricing['grand_total'], Decimal('1080.00'))

    def test_cod_checkout_deducts_stock_generates_invoice_and_cancel_restores_stock(self):
        self.client.force_login(self.user)
        Cart.objects.create(user=self.user, product=self.dress, quantity=2, size='M')

        r_order = self.client.post(
            reverse('place_order'),
            {
                'address': '101 Blush Avenue, Mumbai',
                'phone': '9876543210',
                'payment_method': 'Cash on Delivery',
            },
        )
        self.assertEqual(r_order.status_code, 302)
        order = Order.objects.get(user=self.user)
        self.assertEqual(order.total_price, Decimal('2400.00'))
        self.dress.refresh_from_db()
        self.assertEqual(self.dress.stock, 2)
        self.assertFalse(Cart.objects.filter(user=self.user).exists())

        # PDF invoice download
        r_pdf = self.client.get(reverse('order_invoice', args=[order.pk]))
        self.assertEqual(r_pdf.status_code, 200)
        self.assertEqual(r_pdf['Content-Type'], 'application/pdf')

        # Cancel restores stock
        r_cancel = self.client.post(reverse('cancel_order', args=[order.pk]), {'reason': 'Ordered wrong size'})
        self.assertEqual(r_cancel.status_code, 302)
        order.refresh_from_db()
        self.dress.refresh_from_db()
        self.assertEqual(order.status, 'cancelled')
        self.assertEqual(self.dress.stock, 4)

    def test_razorpay_webhook_rejects_invalid_signature(self):
        body = json.dumps({'event': 'payment.captured'}).encode('utf-8')
        r_bad = self.client.post(
            reverse('razorpay_webhook'),
            data=body,
            content_type='application/json',
            HTTP_X_RAZORPAY_SIGNATURE='invalid_sig',
        )
        self.assertEqual(r_bad.status_code, 400)

        valid_sig = hmac.new(b'test_webhook_secret', body, hashlib.sha256).hexdigest()
        r_ok = self.client.post(
            reverse('razorpay_webhook'),
            data=body,
            content_type='application/json',
            HTTP_X_RAZORPAY_SIGNATURE=valid_sig,
        )
        self.assertEqual(r_ok.status_code, 200)
