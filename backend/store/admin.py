import os
import re
from django import forms
from django.contrib import admin, messages
from django.core.mail import send_mail
from django.conf import settings
from django.db.models import Count, Max
from django.shortcuts import redirect, render
from django.urls import path
from django.utils.html import format_html
from .models import Category, Product, ProductImage, ProductVariant, Wishlist, Review, BackInStockAlert


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", MultipleFileInput(attrs={"multiple": True}))
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        single_file_clean = super().clean
        if not data:
            return []
        if isinstance(data, (list, tuple)):
            return [single_file_clean(d, initial) for d in data if d]
        return [single_file_clean(data, initial)]


def _clean_product_name(filename, prefix, fallback_index):
    stem = os.path.splitext(os.path.basename(filename))[0]
    cleaned = re.sub(r'[_\-]+', ' ', stem)
    cleaned = re.sub(r'\s+', ' ', cleaned).strip()
    # If filename is only digits/hashes or generic download*, fall back to prefix + index
    if (
        not cleaned
        or re.fullmatch(r'[\d\s]+', cleaned)
        or re.fullmatch(r'(download|img|image|photo|whatsapp image)[\d\s]*', cleaned, re.IGNORECASE)
    ):
        return f"{prefix} {fallback_index}"
    # Remove noisy filler suffixes
    cleaned = re.sub(r'\b(inspiration|style inspiration|outfit)\b', '', cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r'\s+', ' ', cleaned).strip()
    return cleaned.title() or f"{prefix} {fallback_index}"


class BulkNewProductsForm(forms.Form):
    category = forms.ModelChoiceField(
        queryset=Category.objects.all(),
        label="Category",
    )
    name_prefix = forms.CharField(
        max_length=100,
        initial="StyleNest Dress",
        label="Fallback Name Prefix",
        help_text="Used when a photo filename is only digits or 'download' (e.g. StyleNest Dress 1).",
    )
    price = forms.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=0,
        label="Base Price (₹)",
    )
    vary_prices = forms.BooleanField(
        required=False,
        initial=True,
        label="Vary prices realistically across batch",
        help_text="Automatically varies each uploaded item around Base Price (₹x49 / ₹x99 endings) so the storefront looks natural.",
    )
    discount_price = forms.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=0,
        required=False,
        label="Discount Price (₹, optional)",
        help_text="Leave blank if these products are not on sale.",
    )
    stock = forms.IntegerField(
        min_value=0,
        initial=10,
        label="Default Stock (per product)",
    )
    auto_variants = forms.BooleanField(
        required=False,
        initial=True,
        label="Create default size variants",
        help_text="Adds XS–XL stock rows for apparel, or One Size (OS) for Bags & Accessories.",
    )
    description = forms.CharField(
        widget=forms.Textarea(attrs={'rows': 3}),
        initial="Curated from the latest StyleNest collection. Effortless fit, timeless finish.",
        label="Default Description",
    )
    is_featured = forms.BooleanField(
        required=False,
        label="Mark all as Featured",
    )
    auto_ai_copy = forms.BooleanField(
        required=False,
        initial=True,
        label="✨ Auto-name & write descriptions with AI",
        help_text="Uses Gemini Vision when GEMINI_API_KEY is set, or smart color + category naming offline.",
    )
    images = MultipleFileField(
        required=True,
        label="Select Product Photos",
        help_text="Hold Ctrl (Windows) or Cmd (Mac) / Shift to select multiple photos. Each photo creates 1 separate product card.",
    )


class ProductAdminForm(forms.ModelForm):
    bulk_gallery_images = MultipleFileField(
        required=False,
        label="Upload Multiple Gallery Images (for THIS product)",
        help_text="Adds extra angle/color photos to this single product's gallery.",
    )
    bulk_gallery_color = forms.CharField(
        required=False,
        max_length=50,
        label="Color Tag for Bulk Gallery Upload (Optional)",
        help_text="Example: Wine, Blush, Black — applies to all gallery images selected above.",
    )

    class Meta:
        model = Product
        fields = "__all__"


class ProductImageInline(admin.TabularInline):
    model = ProductImage
    extra = 1
    fields = ('image', 'color', 'alt_text', 'sort_order')


class ProductVariantInline(admin.TabularInline):
    model = ProductVariant
    extra = 1
    fields = ('size', 'color', 'sku', 'stock', 'is_active')


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    form = ProductAdminForm
    list_display = ('product_thumb_and_name', 'category', 'formatted_price', 'stock_badge', 'featured_badge', 'gallery_count')
    list_display_links = ('product_thumb_and_name',)
    list_filter = ('category', 'is_featured')
    list_per_page = 25
    search_fields = ('name', 'description')
    inlines = [ProductImageInline, ProductVariantInline]
    actions = ['ai_auto_name_and_describe', 'notify_wishlist_price_drop']

    @admin.display(description='Product', ordering='name')
    def product_thumb_and_name(self, obj):
        if obj.image:
            thumb = format_html(
                '<img src="{}" loading="lazy" alt="{}" style="width:40px;height:48px;object-fit:cover;border-radius:8px;border:1px solid #E8D4D1;flex-shrink:0;">',
                obj.image.url,
                obj.name,
            )
        else:
            thumb = format_html(
                '<span style="width:40px;height:48px;border-radius:8px;background:#FAF0EE;border:1px solid #E8D4D1;display:inline-flex;align-items:center;justify-content:center;color:#8A3A4E;flex-shrink:0;"><i class="{}"></i></span>',
                'bi bi-image',
            )
        drop_note = ''
        if obj.is_upcoming_drop:
            drop_note = format_html('<div style="font-size:11px;color:#8A3A4E;margin-top:2px;">{}</div>', 'Drop scheduled')
        return format_html(
            '<div style="display:flex;align-items:center;gap:10px;min-width:165px;">{}<div><div style="font-weight:600;color:#24171A;">{}</div>{}</div></div>',
            thumb,
            obj.name,
            drop_note,
        )

    @admin.display(description='Price', ordering='price')
    def formatted_price(self, obj):
        if obj.on_sale:
            return format_html(
                '<span style="font-weight:700;color:#5C1A2B;">₹{}</span> <span style="text-decoration:line-through;color:#7A6368;font-size:11.5px;margin-left:4px;">₹{}</span>',
                f"{int(round(obj.discount_price)):,}",
                f"{int(round(obj.price)):,}",
            )
        return format_html('<span style="font-weight:600;color:#24171A;">₹{}</span>', f"{int(round(obj.price)):,}")

    @admin.display(description='Stock')
    def stock_badge(self, obj):
        qty = obj.total_stock
        if qty <= 0:
            bg, fg, label = '#9E2A3B', '#FFFFFF', 'Sold Out'
        elif qty <= 5:
            bg, fg, label = '#F2D5D1', '#3E0F1C', f'Low ({qty})'
        else:
            bg, fg, label = '#E8F3ED', '#2F6F52', f'In Stock ({qty})'
        return format_html(
            '<span style="display:inline-block;padding:4px 10px;border-radius:999px;background:{};color:{};font-size:11.5px;font-weight:600;white-space:nowrap;">{}</span>',
            bg,
            fg,
            label,
        )

    @admin.display(description='Spotlight', ordering='is_featured')
    def featured_badge(self, obj):
        if obj.is_featured:
            return format_html(
                '<span style="display:inline-block;padding:4px 10px;border-radius:999px;background:#FAF0EE;color:#5C1A2B;border:1px solid #D6B7B2;font-size:11px;font-weight:600;">{}</span>',
                'Featured',
            )
        return format_html('<span style="color:#9A868A;font-size:12px;">{}</span>', '—')

    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path(
                'bulk-upload-products/',
                self.admin_site.admin_view(self.bulk_upload_products_view),
                name='store_product_bulk_upload',
            ),
        ]
        return custom_urls + urls

    def bulk_upload_products_view(self, request):
        if request.method == 'POST':
            form = BulkNewProductsForm(request.POST, request.FILES)
            if form.is_valid():
                category = form.cleaned_data['category']
                prefix = (form.cleaned_data['name_prefix'] or 'StyleNest Item').strip()
                base_price = form.cleaned_data['price']
                vary_prices = form.cleaned_data['vary_prices']
                discount_price = form.cleaned_data['discount_price']
                stock = form.cleaned_data['stock']
                auto_variants = form.cleaned_data['auto_variants']
                description = form.cleaned_data['description']
                is_featured = form.cleaned_data['is_featured']
                auto_ai_copy = form.cleaned_data['auto_ai_copy']
                files = form.cleaned_data['images']

                from decimal import Decimal
                price_offsets = [-200, -100, 0, 100, 200, 300, -50, 150, 350, 450]
                cat_lower = category.name.lower()
                is_one_size_cat = ('bag' in cat_lower) or ('accessor' in cat_lower)
                apparel_sizes = [('XS', 1), ('S', 2), ('M', 3), ('L', 2), ('XL', 2)]

                fallback_idx = 1
                created_count = 0
                from .ai_vision import generate_product_copy
                for idx, uploaded in enumerate(files):
                    name = _clean_product_name(uploaded.name, prefix, fallback_idx)
                    item_desc = description
                    if auto_ai_copy:
                        try:
                            uploaded.seek(0)
                            img_bytes = uploaded.read()
                            uploaded.seek(0)
                            ai_name, ai_desc, _mode = generate_product_copy(
                                img_bytes,
                                mime_type=getattr(uploaded, 'content_type', 'image/jpeg') or 'image/jpeg',
                                category_name=category.name,
                                fallback_name=name,
                            )
                            if ai_name:
                                name = ai_name
                            if ai_desc:
                                item_desc = ai_desc
                        except Exception:
                            pass
                    if name == f"{prefix} {fallback_idx}":
                        fallback_idx += 1

                    item_price = base_price
                    item_discount = discount_price
                    if vary_prices and base_price > 0:
                        raw_val = max(199, int(base_price) + price_offsets[idx % len(price_offsets)])
                        # Round to clean boutique ending (x49 or x99)
                        item_price = Decimal((raw_val // 50) * 50 + 49 if (idx % 2 == 0) else (raw_val // 100) * 100 + 99)
                        if discount_price and discount_price < base_price:
                            ratio = float(discount_price) / float(base_price)
                            d_raw = max(149, int(float(item_price) * ratio))
                            cand = Decimal((d_raw // 50) * 50 + 49)
                            item_discount = cand if cand < item_price else None

                    created_product = Product.objects.create(
                        category=category,
                        name=name[:200],
                        description=item_desc,
                        price=item_price,
                        discount_price=item_discount,
                        stock=stock,
                        image=uploaded,
                        is_featured=is_featured,
                    )
                    if auto_variants:
                        if is_one_size_cat:
                            ProductVariant.objects.create(
                                product=created_product,
                                size='OS',
                                sku=f'SN-ITEM-{created_product.pk:03d}-OS',
                                stock=max(0, stock),
                                is_active=True,
                            )
                        else:
                            total = max(10, stock)
                            allocs = [max(1, (total * w) // 10) for _, w in apparel_sizes]
                            allocs[2] += total - sum(allocs)
                            for (sz, _), st in zip(apparel_sizes, allocs):
                                ProductVariant.objects.create(
                                    product=created_product,
                                    size=sz,
                                    sku=f'SN-ITEM-{created_product.pk:03d}-{sz}',
                                    stock=st,
                                    is_active=True,
                                )
                            created_product.stock = sum(allocs)
                            created_product.save(update_fields=['stock'])
                    created_count += 1

                messages.success(
                    request,
                    f"Created {created_count} new separate product card(s) in '{category.name}'!",
                )
                return redirect('admin:store_product_changelist')
        else:
            form = BulkNewProductsForm()

        context = {
            **self.admin_site.each_context(request),
            'title': 'Bulk Upload New Products',
            'form': form,
            'opts': self.model._meta,
        }
        return render(request, 'admin/store/product/bulk_upload.html', context)

    def gallery_count(self, obj):
        return obj.gallery_images.count() + (1 if obj.image else 0)
    gallery_count.short_description = "Imgs"

    def save_model(self, request, obj, form, change):
        files = form.cleaned_data.get('bulk_gallery_images') or []
        color_tag = (form.cleaned_data.get('bulk_gallery_color') or '').strip()

        if files and not obj.image:
            obj.image = files[0]
            remaining_files = files[1:]
        else:
            remaining_files = files

        super().save_model(request, obj, form, change)

        if remaining_files:
            max_order = obj.gallery_images.aggregate(m=Max('sort_order'))['m'] or 0
            for idx, uploaded in enumerate(remaining_files, start=1):
                ProductImage.objects.create(
                    product=obj,
                    image=uploaded,
                    color=color_tag,
                    alt_text=obj.name,
                    sort_order=max_order + idx,
                )

    @admin.action(description='✨ Auto-name & write descriptions from photo (AI)')
    def ai_auto_name_and_describe(self, request, queryset):
        from .ai_vision import generate_product_copy_for_instance
        updated = 0
        used_gemini = False
        for product in queryset.select_related('category'):
            res = generate_product_copy_for_instance(product)
            if not res:
                continue
            new_name, new_desc, mode = res
            if mode == 'gemini':
                used_gemini = True
            product.name = new_name
            product.description = new_desc
            product.save(update_fields=['name', 'description'])
            updated += 1
        engine = "Gemini Vision AI" if used_gemini else "smart color-aware generator"
        self.message_user(request, f"Updated {updated} product(s) using {engine}!")

    @admin.action(description='Email wishlist users about current sale price')
    def notify_wishlist_price_drop(self, request, queryset):
        sent = 0
        for product in queryset:
            if not product.on_sale:
                continue
            wishes = Wishlist.objects.filter(product=product).select_related('user')
            recipients = [w.user.email for w in wishes if w.user.email]
            if not recipients:
                continue
            try:
                send_mail(
                    subject=f"PRICE DROP: {product.name} is now ₹{int(product.discount_price)} | STYLENEST",
                    message=(
                        f"Your saved piece just went on sale!\n\n"
                        f"{product.name}\n"
                        f"Was: ₹{int(product.price)} -> Now: ₹{int(product.discount_price)}\n\n"
                        f"Shop it before your size sells out!\n\nWith warmth,\nThe StyleNest Team"
                    ),
                    from_email=getattr(settings, 'DEFAULT_FROM_EMAIL', 'no-reply@stylenest.local'),
                    recipient_list=recipients,
                    fail_silently=True,
                )
                sent += len(recipients)
            except Exception:
                pass
        self.message_user(request, f"Sent {sent} price-drop email(s).")


@admin.register(ProductVariant)
class ProductVariantAdmin(admin.ModelAdmin):
    list_display = ('product', 'size', 'color', 'sku', 'stock', 'is_active')
    list_filter = ('size', 'is_active', 'product__category')
    search_fields = ('product__name', 'color', 'sku')


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):
    list_display = ('product', 'user', 'rating', 'fit_feedback', 'is_verified_buyer', 'created_at')
    list_filter = ('rating', 'fit_feedback', 'is_verified_buyer')
    search_fields = ('product__name', 'user__username', 'comment')


@admin.register(BackInStockAlert)
class BackInStockAlertAdmin(admin.ModelAdmin):
    list_display = ('email', 'product', 'variant', 'notified', 'created_at')
    list_filter = ('notified', 'created_at')
    search_fields = ('email', 'product__name')
    actions = ['send_restock_notifications']

    @admin.action(description='Send back-in-stock emails for in-stock items')
    def send_restock_notifications(self, request, queryset):
        sent = 0
        for alert in queryset.filter(notified=False).select_related('product', 'variant'):
            available = alert.variant.stock if alert.variant else alert.product.total_stock
            if available <= 0:
                continue
            variant_label = f" ({alert.variant.size}{' / ' + alert.variant.color if alert.variant.color else ''})" if alert.variant else ""
            try:
                send_mail(
                    subject=f"IT'S BACK: {alert.product.name}{variant_label} | STYLENEST",
                    message=(
                        f"Good news!\n\n"
                        f"{alert.product.name}{variant_label} is back in stock ({available} available).\n"
                        f"Grab it before it sells out again!\n\n"
                        f"Stay Bold,\nThe StyleNest Team"
                    ),
                    from_email=getattr(settings, 'DEFAULT_FROM_EMAIL', 'no-reply@stylenest.local'),
                    recipient_list=[alert.email],
                    fail_silently=True,
                )
            except Exception:
                pass
            alert.notified = True
            alert.save(update_fields=['notified'])
            sent += 1
        self.message_user(request, f"Sent {sent} back-in-stock notification(s).")


admin.site.site_header = "StyleNest Admin"
admin.site.site_title = "StyleNest Admin"
admin.site.index_title = "Store Management"
admin.site.index_template = 'admin/store_index.html'

# Inject live KPI metrics into the Django Admin home page
_original_admin_index = admin.site.index


def _stylenest_admin_index(request, extra_context=None):
    from decimal import Decimal
    from django.contrib.auth.models import User
    from django.db.models import Sum, Count, Q
    from orders.models import Coupon, Order
    from accounts.models import Address

    extra = dict(extra_context or {})
    revenue = Order.objects.exclude(status='cancelled').aggregate(t=Sum('total_price'))['t'] or Decimal('0.00')
    low_vars = ProductVariant.objects.filter(is_active=True, stock__lte=5).count()
    low_prods = Product.objects.annotate(
        active_var_count=Count('variants', filter=Q(variants__is_active=True))
    ).filter(active_var_count=0, stock__lte=5).count()

    extra['sn_kpis'] = {
        'revenue': revenue,
        'revenue_fmt': f"{int(round(revenue)):,}",
        'orders': Order.objects.count(),
        'products': Product.objects.count(),
        'customers': User.objects.filter(is_staff=False).count(),
        'low_stock': low_vars + low_prods,
    }
    extra['sn_cards'] = [
        {
            'icon': 'bi-bag-heart', 'title': 'Products', 'count': Product.objects.count(),
            'desc': 'Edit dresses, bags, sale prices, drops, gallery photos & run AI Auto-Namer.',
            'list_url': '/admin/store/product/', 'add_url': '/admin/store/product/add/',
        },
        {
            'icon': 'bi-box-seam', 'title': 'Orders', 'count': Order.objects.count(),
            'desc': 'Process shipments, add tracking numbers, handle returns & refunds.',
            'list_url': '/admin/orders/order/', 'add_url': '',
        },
        {
            'icon': 'bi-tags', 'title': 'Categories', 'count': Category.objects.count(),
            'desc': 'Organize storefront collections like Dresses, Bags, Tops & Accessories.',
            'list_url': '/admin/store/category/', 'add_url': '/admin/store/category/add/',
        },
        {
            'icon': 'bi-ticket-perforated', 'title': 'Coupons & Offers', 'count': Coupon.objects.count(),
            'desc': 'Create promo codes, percentage discounts, caps & first-order rules.',
            'list_url': '/admin/orders/coupon/', 'add_url': '/admin/orders/coupon/add/',
        },
        {
            'icon': 'bi-sliders2', 'title': 'Size & Color Variants', 'count': ProductVariant.objects.count(),
            'desc': 'Track per-size & per-color inventory and SKUs across your catalog.',
            'list_url': '/admin/store/productvariant/', 'add_url': '/admin/store/productvariant/add/',
        },
        {
            'icon': 'bi-star', 'title': 'Customer Reviews', 'count': Review.objects.count(),
            'desc': 'Moderate ratings, fit feedback, photos & Verified Buyer badges.',
            'list_url': '/admin/store/review/', 'add_url': '',
        },
        {
            'icon': 'bi-bell', 'title': 'Restock Alerts', 'count': BackInStockAlert.objects.filter(notified=False).count(),
            'desc': 'See waitlisted shoppers and send one-click back-in-stock emails.',
            'list_url': '/admin/store/backinstockalert/', 'add_url': '',
        },
        {
            'icon': 'bi-people', 'title': 'Users & Staff', 'count': User.objects.count(),
            'desc': 'Manage customer accounts, staff permissions & superuser access.',
            'list_url': '/admin/auth/user/', 'add_url': '/admin/auth/user/add/',
        },
        {
            'icon': 'bi-geo-alt', 'title': 'Saved Addresses', 'count': Address.objects.count(),
            'desc': 'View customer delivery address book entries and defaults.',
            'list_url': '/admin/accounts/address/', 'add_url': '',
        },
    ]
    return _original_admin_index(request, extra_context=extra)


admin.site.index = _stylenest_admin_index


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ('name', 'product_count')
    search_fields = ('name',)

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(_product_count=Count('product'))

    @admin.display(description='Products', ordering='_product_count')
    def product_count(self, obj):
        return obj._product_count


admin.site.register(Wishlist)
admin.site.register(ProductImage)
