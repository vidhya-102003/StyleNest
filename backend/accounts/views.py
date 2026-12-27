from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.utils.http import url_has_allowed_host_and_scheme

from cart.utils import merge_session_cart_to_user
from decimal import Decimal
from django.conf import settings
from django.db import IntegrityError
from django.db.models import Sum, Q
from django.utils import timezone
from orders.models import Coupon, Order
from store.models import Wishlist
from .forms import RegisterForm, ProfileForm, AddressForm
from .models import Address


def _safe_next_url(request, default='home'):
    next_url = request.POST.get('next') or request.GET.get('next') or ''
    if next_url and url_has_allowed_host_and_scheme(
        url=next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return next_url
    return None


def register_view(request):
    next_url = _safe_next_url(request)
    if request.method == 'POST':
        form = RegisterForm(request.POST)
        if form.is_valid():
            try:
                user = form.save()
                login(request, user)
                merge_session_cart_to_user(request, user)
                messages.success(
                    request,
                    f"Welcome to StyleNest, {user.first_name or user.username}!",
                    extra_tags='welcome',
                )
                return redirect(next_url or 'home')
            except IntegrityError:
                form.add_error('email', 'An account with this email already exists.')
            except Exception:
                form.add_error(None, 'Something went wrong while creating your account. Please try again.')
    else:
        form = RegisterForm()
    return render(request, 'accounts/register.html', {'form': form, 'next': next_url or ''})


from django.contrib.auth.models import User


def login_view(request):
    next_url = _safe_next_url(request)
    if request.method == 'POST':
        post_data = request.POST.copy()
        identifier = (post_data.get('username') or '').strip()
        if '@' in identifier:
            matched_users = User.objects.filter(email__iexact=identifier)
            if matched_users.count() == 1:
                post_data['username'] = matched_users.first().username
        form = AuthenticationForm(data=post_data)
        if form.is_valid():
            user = form.get_user()
            login(request, user)
            if not request.POST.get('remember_me'):
                request.session.set_expiry(0)
            else:
                request.session.set_expiry(1209600)
            merge_session_cart_to_user(request, user)
            return redirect(next_url or 'home')
    else:
        form = AuthenticationForm()
    return render(request, 'accounts/login.html', {'form': form, 'next': next_url or ''})


def logout_view(request):
    logout(request)
    return redirect('login')


@login_required
def dashboard_view(request):
    user_orders = Order.objects.filter(user=request.user).order_by('-created_at')
    recent_orders = user_orders[:5]
    total_orders = user_orders.count()

    spend_agg = user_orders.exclude(status='cancelled').aggregate(total=Sum('total_price'))
    total_spend = spend_agg['total'] or Decimal('0.00')
    rupees_per_point = int(getattr(settings, 'LOYALTY_RUPEES_PER_POINT', 10))
    loyalty_points = int(total_spend // rupees_per_point) if rupees_per_point > 0 else 0

    if loyalty_points >= 1000:
        loyalty_tier = 'Wine VIP'
    elif loyalty_points >= 300:
        loyalty_tier = 'Rose Gold'
    else:
        loyalty_tier = 'Blush Member'

    active_order = (
        user_orders.filter(status__in=('pending', 'processing', 'shipped'))
        .prefetch_related('items__product')
        .first()
    )

    wishlist_qs = Wishlist.objects.filter(user=request.user).select_related('product').order_by('-added_at')
    wishlist_count = wishlist_qs.count()
    wishlist_preview = list(wishlist_qs[:4])

    now = timezone.now()
    available_coupons = list(
        Coupon.objects.filter(is_active=True)
        .filter(Q(valid_from__isnull=True) | Q(valid_from__lte=now))
        .filter(Q(valid_until__isnull=True) | Q(valid_until__gte=now))[:4]
    )

    default_address = Address.objects.filter(user=request.user, is_default=True).first()
    address_count = Address.objects.filter(user=request.user).count()

    return render(request, 'accounts/dashboard.html', {
        'recent_orders': recent_orders,
        'total_orders': total_orders,
        'total_spend': total_spend,
        'loyalty_points': loyalty_points,
        'loyalty_tier': loyalty_tier,
        'active_order': active_order,
        'wishlist_count': wishlist_count,
        'wishlist_preview': wishlist_preview,
        'available_coupons': available_coupons,
        'default_address': default_address,
        'address_count': address_count,
    })


@login_required
def profile_view(request):
    if request.method == 'POST':
        form = ProfileForm(request.POST, instance=request.user)
        if form.is_valid():
            form.save()
            messages.success(request, "Profile updated successfully.")
            return redirect('profile')
    else:
        form = ProfileForm(instance=request.user)
    return render(request, 'accounts/profile.html', {'form': form})


@login_required
def address_list_view(request):
    addresses = Address.objects.filter(user=request.user)
    return render(request, 'accounts/addresses.html', {'addresses': addresses})


@login_required
def address_add_view(request):
    next_url = _safe_next_url(request)
    if request.method == 'POST':
        form = AddressForm(request.POST)
        if form.is_valid():
            addr = form.save(commit=False)
            addr.user = request.user
            addr.save()
            messages.success(request, "Address saved.")
            return redirect(next_url or 'address_list')
    else:
        initial = {
            'full_name': request.user.get_full_name() or request.user.username,
        }
        form = AddressForm(initial=initial)
    return render(request, 'accounts/address_form.html', {
        'form': form,
        'title': 'ADD ADDRESS',
        'next': next_url or '',
    })


@login_required
def address_edit_view(request, pk):
    addr = get_object_or_404(Address, pk=pk, user=request.user)
    if request.method == 'POST':
        form = AddressForm(request.POST, instance=addr)
        if form.is_valid():
            form.save()
            messages.success(request, "Address updated.")
            return redirect('address_list')
    else:
        form = AddressForm(instance=addr)
    return render(request, 'accounts/address_form.html', {
        'form': form,
        'title': 'EDIT ADDRESS',
        'address': addr,
    })


@login_required
def address_delete_view(request, pk):
    addr = get_object_or_404(Address, pk=pk, user=request.user)
    if request.method == 'POST':
        was_default = addr.is_default
        addr.delete()
        if was_default:
            next_addr = Address.objects.filter(user=request.user).first()
            if next_addr:
                next_addr.is_default = True
                next_addr.save()
        messages.success(request, "Address removed.")
    return redirect('address_list')


@login_required
def address_set_default_view(request, pk):
    addr = get_object_or_404(Address, pk=pk, user=request.user)
    if request.method == 'POST':
        addr.is_default = True
        addr.save()
        messages.success(request, f"'{addr.label}' set as default address.")
    return redirect('address_list')
