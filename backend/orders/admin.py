from django.contrib import admin
from django.utils import timezone
from django.utils.html import format_html
from .models import Coupon, Order, OrderItem


@admin.register(Coupon)
class CouponAdmin(admin.ModelAdmin):
    list_display = (
        'code', 'discount_badge', 'min_order_display',
        'times_used', 'usage_limit', 'first_order_only', 'valid_until', 'active_pill',
    )
    list_filter = ('discount_type', 'is_active', 'first_order_only')
    search_fields = ('code', 'description')

    @admin.display(description='Discount')
    def discount_badge(self, obj):
        label = f"{int(round(obj.discount_value))}% OFF" if obj.discount_type == 'percent' else f"₹{int(round(obj.discount_value)):,} OFF"
        return format_html('<span style="font-weight:700;color:#5C1A2B;">{}</span>', label)

    @admin.display(description='Min Order', ordering='min_order_amount')
    def min_order_display(self, obj):
        return f"₹{int(round(obj.min_order_amount)):,}"

    @admin.display(description='State', ordering='is_active')
    def active_pill(self, obj):
        bg, fg, label = ('#E8F3ED', '#2F6F52', 'Active') if obj.is_active else ('#FAF0EE', '#7A6368', 'Paused')
        return format_html(
            '<span style="display:inline-block;padding:3px 10px;border-radius:999px;background:{};color:{};font-size:11px;font-weight:600;">{}</span>',
            bg, fg, label,
        )


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    readonly_fields = ('product', 'variant', 'size', 'color', 'quantity', 'price')


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ('order_ref', 'customer_info', 'formatted_total', 'status_badge', 'payment_badge', 'tracking_col', 'created_short')
    list_display_links = ('order_ref',)
    list_filter = ('status', 'paid', 'payment_method', 'refund_status')
    list_per_page = 25
    search_fields = ('id', 'user__username', 'user__email', 'phone', 'tracking_number', 'razorpay_payment_id')
    inlines = [OrderItemInline]
    actions = ['mark_processing', 'mark_shipped', 'mark_delivered']

    @admin.display(description='Order', ordering='id')
    def order_ref(self, obj):
        coupon_html = ''
        if obj.coupon_id:
            coupon_html = format_html(
                '<span style="margin-left:6px;padding:2px 7px;border-radius:999px;background:#FAF0EE;color:#5C1A2B;font-size:10px;font-weight:600;">{}</span>',
                obj.coupon.code,
            )
        return format_html('<span style="font-weight:700;color:#3E0F1C;">#SN-{}</span>{}', obj.pk, coupon_html)

    @admin.display(description='Customer', ordering='user__username')
    def customer_info(self, obj):
        name = obj.user.get_full_name() or obj.user.username
        return format_html(
            '<div style="font-weight:600;color:#24171A;">{}</div><div style="font-size:11px;color:#7A6368;">{}</div>',
            name,
            obj.phone or obj.user.email or '—',
        )

    @admin.display(description='Total', ordering='total_price')
    def formatted_total(self, obj):
        sub = ''
        if obj.discount_amount > 0:
            sub = format_html('<div style="font-size:10.5px;color:#2F6F52;">-₹{} saved</div>', f"{int(round(obj.discount_amount)):,}")
        return format_html(
            '<div><span style="font-weight:700;color:#5C1A2B;">₹{}</span>{}</div>',
            f"{int(round(obj.total_price)):,}",
            sub,
        )

    @admin.display(description='Status', ordering='status')
    def status_badge(self, obj):
        palette = {
            'delivered': ('#2F6F52', '#FFFFFF'),
            'shipped': ('#8A3A4E', '#FFFFFF'),
            'processing': ('#F2D5D1', '#3E0F1C'),
            'cancelled': ('#9E2A3B', '#FFFFFF'),
            'return_requested': ('#FDE8CE', '#7A3E0A'),
        }
        bg, fg = palette.get(obj.status, ('#FAF0EE', '#3E0F1C'))
        return format_html(
            '<span style="display:inline-block;padding:4px 10px;border-radius:999px;background:{};color:{};font-size:11px;font-weight:600;white-space:nowrap;">{}</span>',
            bg, fg, obj.get_status_display(),
        )

    @admin.display(description='Payment', ordering='paid')
    def payment_badge(self, obj):
        if obj.paid:
            return format_html('<span style="display:inline-block;padding:3px 9px;border-radius:999px;background:#E8F3ED;color:#2F6F52;font-size:10.5px;font-weight:700;">{}</span>', 'PAID')
        label = 'COD' if 'cash' in (obj.payment_method or '').lower() else 'UNPAID'
        return format_html('<span style="display:inline-block;padding:3px 9px;border-radius:999px;background:#FAF0EE;color:#7A6368;font-size:10.5px;font-weight:600;">{}</span>', label)

    @admin.display(description='Tracking')
    def tracking_col(self, obj):
        return obj.tracking_number or '—'

    @admin.display(description='Date', ordering='created_at')
    def created_short(self, obj):
        return obj.created_at.strftime('%b %d')
    actions = ['mark_processing', 'mark_shipped', 'mark_delivered']

    @admin.action(description='Mark selected orders as Processing')
    def mark_processing(self, request, queryset):
        for order in queryset:
            order.status = 'processing'
            order.save()

    @admin.action(description='Mark selected orders as Shipped')
    def mark_shipped(self, request, queryset):
        now = timezone.now()
        for order in queryset:
            order.status = 'shipped'
            order.shipped_at = now
            order.save()

    @admin.action(description='Mark selected orders as Delivered')
    def mark_delivered(self, request, queryset):
        now = timezone.now()
        for order in queryset:
            order.status = 'delivered'
            order.delivered_at = now
            order.save()


admin.site.register(OrderItem)
