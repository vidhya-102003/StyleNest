from django.urls import path
from . import views, webhooks

urlpatterns = [
    path('place/', views.place_order, name='place_order'),
    path('coupon/apply/', views.apply_coupon, name='apply_coupon'),
    path('coupon/remove/', views.remove_coupon, name='remove_coupon'),
    path('confirmation/<int:pk>/', views.order_confirmation, name='order_confirmation'),
    path('history/', views.order_history, name='order_history'),
    path('<int:pk>/reorder/', views.reorder, name='reorder'),
    path('<int:pk>/cancel/', views.cancel_order, name='cancel_order'),
    path('<int:pk>/return/', views.request_return, name='request_return'),
    path('<int:pk>/invoice/', views.download_invoice, name='order_invoice'),

    # Razorpay endpoints
    path('razorpay/create/', views.create_razorpay_order, name='razorpay_create_order'),
    path('razorpay/verify/', views.verify_payment, name='razorpay_verify_payment'),
    path('razorpay/webhook/', webhooks.razorpay_webhook, name='razorpay_webhook'),
]
