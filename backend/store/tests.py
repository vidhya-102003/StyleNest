from decimal import Decimal
import html as html_lib
import json
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import Category, Product, Review, Wishlist


@override_settings(ALLOWED_HOSTS=['127.0.0.1', 'localhost', 'testserver'])
class StorefrontAndFeatureTests(TestCase):
    def setUp(self):
        self.cat_wear = Category.objects.create(name="Women's Wear")
        self.cat_bags = Category.objects.create(name='Bags')
        self.dress = Product.objects.create(
            category=self.cat_wear,
            name='Blush Satin Midi Dress',
            description='Flowy evening midi dress',
            price=Decimal('2499.00'),
            discount_price=Decimal('1999.00'),
            stock=5,
            is_featured=True,
        )
        self.bag = Product.objects.create(
            category=self.cat_bags,
            name='Deep Wine Tote',
            description='Structured everyday tote bag',
            price=Decimal('1799.00'),
            stock=4,
        )

    def test_home_renders_category_showcase_and_filters_by_category(self):
        r_all = self.client.get(reverse('home'))
        self.assertEqual(r_all.status_code, 200)
        html_all = html_lib.unescape(r_all.content.decode('utf-8'))
        self.assertIn('<title>Shop All | StyleNest</title>', html_all)
        self.assertIn('sn-category-card', html_all)
        self.assertIn("WOMEN'S WEAR", html_all)
        self.assertIn('BAGS', html_all)
        self.assertIn(reverse('category_detail', args=[self.cat_bags.pk]), html_all)

        # Dedicated category page shows only that category's items
        r_cat_page = self.client.get(reverse('category_detail', args=[self.cat_bags.pk]))
        self.assertEqual(r_cat_page.status_code, 200)
        html_cat_page = r_cat_page.content.decode('utf-8')
        self.assertIn('Deep Wine Tote', html_cat_page)
        self.assertNotIn('Blush Satin Midi Dress', html_cat_page)

        r_bags = self.client.get(reverse('home'), {'category': self.cat_bags.pk})
        self.assertEqual(r_bags.status_code, 200)
        html_bags = r_bags.content.decode('utf-8')
        collection_part = html_bags.split('id="collection"')[1]
        self.assertIn('Deep Wine Tote', collection_part)
        self.assertNotIn('Blush Satin Midi Dress', collection_part)

        # Using search/price filters from home redirects to dedicated /shop/ results page
        r_redir = self.client.get(reverse('home'), {'max_price': '1900'})
        self.assertEqual(r_redir.status_code, 302)
        self.assertIn('/shop/', r_redir['Location'])

        r_shop = self.client.get(reverse('shop'), {'max_price': '1900'})
        self.assertEqual(r_shop.status_code, 200)
        html_shop = r_shop.content.decode('utf-8')
        self.assertIn('Deep Wine Tote', html_shop)
        self.assertNotIn('Blush Satin Midi Dress', html_shop)
        self.assertNotIn('heroCarousel', html_shop)

    def test_search_suggest_returns_matching_products(self):
        r = self.client.get(reverse('search_suggest'), {'q': 'Satin'})
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(len(data['results']), 1)
        self.assertEqual(data['results'][0]['name'], 'Blush Satin Midi Dress')
        self.assertEqual(data['results'][0]['price'], 1999)

    def test_wishlist_toggle_and_review_submission(self):
        user = User.objects.create_user(username='shopper', email='shop@stylenest.test', password='StylePass123!')
        self.client.force_login(user)

        r_add = self.client.post(
            reverse('toggle_wishlist', args=[self.dress.pk]),
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(r_add.status_code, 200)
        self.assertEqual(r_add.json()['action'], 'added')
        self.assertTrue(Wishlist.objects.filter(user=user, product=self.dress).exists())

        r_rev = self.client.post(
            reverse('submit_review', args=[self.dress.pk]),
            {'rating': 5, 'fit_feedback': 'true_to_size', 'comment': 'Fits beautifully!'},
        )
        self.assertEqual(r_rev.status_code, 302)
        rev = Review.objects.get(user=user, product=self.dress)
        self.assertEqual(rev.rating, 5)
        self.assertEqual(self.dress.fit_summary()['true_to_size_pct'], 100)

    def test_concierge_local_fallback_and_stylist_page(self):
        r_chat = self.client.post(
            reverse('concierge_chat'),
            data=json.dumps({'message': 'show me bags under 2000'}),
            content_type='application/json',
        )
        self.assertEqual(r_chat.status_code, 200)
        payload = r_chat.json()
        self.assertIn('reply', payload)

        r_stylist_home = self.client.get(reverse('ai_stylist'))
        self.assertEqual(r_stylist_home.status_code, 200)
        html_home = r_stylist_home.content.decode('utf-8')
        self.assertIn('AI Look of the Day', html_home)
        self.assertIn('Browse Outfits by Occasion', html_home)

        r_stylist = self.client.get(reverse('ai_stylist'), {'occasion': 'date_night', 'budget': '5000'})
        self.assertEqual(r_stylist.status_code, 200)
        self.assertIn('Looks Curated for You', r_stylist.content.decode('utf-8'))
