from django.urls import path
from . import views, analytics_and_stylist, concierge, ai_vision

urlpatterns = [
    path('', views.home, name='home'),
    path('shop/', views.shop_results, name='shop'),
    path('category/<int:pk>/', views.category_detail, name='category_detail'),
    path('api/search-suggest/', views.search_suggest, name='search_suggest'),
    path('api/concierge/', concierge.concierge_chat, name='concierge_chat'),
    path('visual-search/', ai_vision.visual_search_view, name='visual_search'),
    path('stylist/', analytics_and_stylist.ai_stylist, name='ai_stylist'),
    path('analytics/', analytics_and_stylist.analytics_dashboard, name='analytics_dashboard'),
    path('analytics/orders/<int:pk>/status/', analytics_and_stylist.admin_update_order_status, name='admin_update_order_status'),
    path('product/<int:pk>/', views.product_detail, name='product_detail'),
    path('product/<int:pk>/notify/', views.back_in_stock_alert, name='back_in_stock_alert'),
    path('wishlist/', views.wishlist_view, name='wishlist'),
    path('wishlist/toggle/<int:pk>/', views.toggle_wishlist, name='toggle_wishlist'),
    path('product/<int:pk>/review/', views.submit_review, name='submit_review'),
]
