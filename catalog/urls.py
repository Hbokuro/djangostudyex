from django.urls import path

from . import manager_views, public
from .addresses import suggest
from .schedule_editor import schedule_generate


urlpatterns = [
    path('', public.catalog, name='public_catalog'),
    path('catalog/<int:pk>/', public.detail, name='public_detail'),
    path('manager/catalog/', manager_views.manager_list, name='manager_list'),
    path('manager/catalog/new/', manager_views.manager_new, name='manager_new'),
    path('manager/catalog/addresses/', suggest, name='suggest_addresses'),
    path('manager/catalog/schedule/generate/', schedule_generate, name='schedule_generate'),
    path('manager/catalog/<int:pk>/edit/', manager_views.manager_edit, name='manager_edit'),
    path('manager/catalog/<int:pk>/preview/', public.detail, {'preview': True}, name='public_preview'),
    path('manager/catalog/<int:pk>/rows/<str:key>/', manager_views.manager_row, name='manager_row'),
    path('manager/catalog/<int:pk>/status/<str:operation>/', manager_views.manager_status, name='manager_status'),
]
