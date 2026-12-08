from django.urls import path

from . import manager_catalog_edit as manager, public
from .addresses import suggest


urlpatterns = [
    path('', public.catalog, name='public_catalog'),
    path('catalog/<int:pk>/', public.detail, name='public_detail'),
    path('manager/catalog/', manager.manager_list, name='manager_list'),
    path('manager/catalog/new/', manager.manager_new, name='manager_new'),
    path('manager/catalog/addresses/', suggest, name='suggest_addresses'),
    path('manager/catalog/<int:pk>/edit/', manager.manager_edit, name='manager_edit'),
    path('manager/catalog/<int:pk>/delete/', manager.manager_delete, name='manager_delete'),
    path('manager/catalog/<int:pk>/preview/', public.detail, {'preview': True}, name='public_preview'),
    path('manager/catalog/<int:pk>/rows/<str:key>/', manager.manager_row, name='manager_row'),
    path('manager/catalog/<int:pk>/rows/schedule/<int:rule_index>/', manager.manager_window_row, name='manager_window_row'),
    path('manager/catalog/<int:pk>/status/<str:operation>/', manager.manager_status, name='manager_status'),
]
