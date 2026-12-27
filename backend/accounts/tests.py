from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import Address


@override_settings(
    ALLOWED_HOSTS=['127.0.0.1', 'localhost', 'testserver'],
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
)
class AccountsAuthAndAddressTests(TestCase):
    def test_register_page_renders_modern_fields_only(self):
        response = self.client.get(reverse('register'))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode('utf-8')
        self.assertIn('name="first_name"', html)
        self.assertIn('name="email"', html)
        self.assertIn('name="password"', html)
        self.assertIn('name="confirm_password"', html)
        self.assertNotIn('name="username"', html)
        self.assertNotIn('Continue with Google', html)

    def test_register_valid_creates_user_and_welcome_card(self):
        response = self.client.post(
            reverse('register'),
            {
                'first_name': 'Aria Rose',
                'email': 'Aria@StyleNest.test',
                'password': 'StylePass123!',
                'confirm_password': 'StylePass123!',
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        user = User.objects.get(email='aria@stylenest.test')
        self.assertEqual(user.first_name, 'Aria')
        self.assertEqual(user.last_name, 'Rose')
        self.assertTrue(user.check_password('StylePass123!'))
        self.assertIn('snWelcomeCard', response.content.decode('utf-8'))

    def test_register_rejects_mismatch_and_duplicate_email(self):
        User.objects.create_user(username='existing', email='taken@stylenest.test', password='StylePass123!')

        mismatch = self.client.post(
            reverse('register'),
            {
                'first_name': 'Aria Rose',
                'email': 'new@stylenest.test',
                'password': 'StylePass123!',
                'confirm_password': 'Different123!',
            },
        )
        self.assertEqual(mismatch.status_code, 200)
        self.assertIn('Passwords do not match', mismatch.content.decode('utf-8'))

        dup = self.client.post(
            reverse('register'),
            {
                'first_name': 'Aria Rose',
                'email': 'TAKEN@StyleNest.test',
                'password': 'StylePass123!',
                'confirm_password': 'StylePass123!',
            },
        )
        self.assertEqual(dup.status_code, 200)
        self.assertIn('already exists', dup.content.decode('utf-8'))

    def test_login_supports_email_and_username_and_remember_me(self):
        User.objects.create_user(username='chicuser', email='chic@stylenest.test', password='StylePass123!')

        r_email = self.client.post(
            reverse('login'),
            {'username': 'CHIC@StyleNest.test', 'password': 'StylePass123!', 'remember_me': 'on'},
        )
        self.assertEqual(r_email.status_code, 302)
        self.assertGreater(self.client.session.get_expiry_age(), 86400)

        self.client.logout()
        r_user = self.client.post(
            reverse('login'),
            {'username': 'chicuser', 'password': 'StylePass123!'},
        )
        self.assertEqual(r_user.status_code, 302)
        self.assertTrue(self.client.session.get_expire_at_browser_close())

    def test_login_topbar_has_no_bypass_links_and_dashboard_requires_login(self):
        r_login = self.client.get(reverse('login'))
        topbar = r_login.content.decode('utf-8').split('sn-login-topbar')[1].split('</header>')[0]
        self.assertNotIn('<a ', topbar)

        r_dash = self.client.get(reverse('dashboard'))
        self.assertEqual(r_dash.status_code, 302)
        self.assertIn('/accounts/login/', r_dash['Location'])

    def test_address_book_crud_and_default_switch(self):
        user = User.objects.create_user(username='addruser', email='addr@stylenest.test', password='StylePass123!')
        self.client.force_login(user)

        self.client.post(
            reverse('address_add'),
            {
                'label': 'Home',
                'full_name': 'Addr User',
                'phone': '9876543210',
                'street': '12 Rose Lane',
                'city': 'Mumbai',
                'state': 'MH',
                'pincode': '400001',
            },
        )
        first = Address.objects.get(user=user, label='Home')
        self.assertTrue(first.is_default)

        self.client.post(
            reverse('address_add'),
            {
                'label': 'Studio',
                'full_name': 'Addr User',
                'phone': '9876543211',
                'street': '44 Wine Ave',
                'city': 'Mumbai',
                'state': 'MH',
                'pincode': '400002',
                'is_default': 'on',
            },
        )
        first.refresh_from_db()
        second = Address.objects.get(user=user, label='Studio')
        self.assertFalse(first.is_default)
        self.assertTrue(second.is_default)
