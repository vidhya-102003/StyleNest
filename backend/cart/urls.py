from django.urls import path
from . import views

urlpatterns = [
    path('', views.cart_detail, name='cart_detail'),
    path('add/<int:pk>/', views.add_to_cart, name='add_to_cart'),
    path('update/<str:item_key>/', views.update_cart_qty, name='update_cart_qty'),
    path('remove/<str:item_key>/', views.remove_from_cart, name='remove_from_cart'),
]
