from django.contrib.auth.views import LogoutView
from django.urls import path
from book import accounts, views as v

urlpatterns = [
    path('',v.home,name='home'),path('login/',v.SignIn.as_view(),name='login'),
    path('orders/', v.home, name='orders'),
    path('api/orders/', v.orders),
    path('setup/',accounts.first_owner,name='first-owner'),path('accounts/',accounts.users,name='accounts'),
    path('account/',accounts.security,name='account-security'),
    path('accounts/backups/', accounts.backups, name='backups'),
    path('accounts/<int:pk>/',accounts.security,name='child-security'),
    path('logout/',LogoutView.as_view(),name='logout'),path('assets/<str:name>',v.asset),
    path('api/state/',v.ledger_state),path('api/categories/',v.create_category),
    path('api/category/<int:key>/',v.change_category),path('api/history/<int:key>/',v.history),
    path('api/quote/<int:key>/',v.quote),path('api/buy/<int:key>/',v.new_purchase),
    path('api/buy/<int:key>/<int:pk>/',v.change_purchase),path('export.csv',v.export_csv),
    path('api/trash/', v.trash),
    path('api/trash/<int:key>/<int:pk>/', v.change_trashed_purchase),
]
