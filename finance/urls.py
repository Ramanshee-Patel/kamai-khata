from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("setup/", views.onboarding, name="onboarding"),
    path("entries/<int:pk>/edit/", views.entry_edit, name="entry_edit"),
    path("entries/<int:pk>/vault/", views.vault_choice, name="vault_choice"),
    path("vaults/move/", views.vault_move, name="vault_move"),
    path("entries/<int:pk>/delete/", views.delete_entry, name="delete_entry"),
    path("nudge/", views.nudge, name="nudge"),
    path("history/", views.history, name="history"),
    path("goals/", views.goals, name="goals"),
    path("goals/<int:pk>/fund/", views.goal_fund, name="goal_fund"),
    path("goals/<int:pk>/edit/", views.goal_edit, name="goal_edit"),
    path("goals/<int:pk>/delete/", views.goal_delete, name="goal_delete"),
    path("speak/", views.speak, name="speak"),
    path("notifications/", views.notifications, name="notifications"),
    path("vaults/", views.vaults, name="vaults"),
    path("signup/", views.signup, name="signup"),
    path("login/", auth_views.LoginView.as_view(template_name="finance/login.html",
                                                redirect_authenticated_user=True), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
]
