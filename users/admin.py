from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin

from users.models import User


@admin.register(User)
class UserAdmin(DjangoUserAdmin):
	list_display = (
		"username",
		"email",
		"first_name",
		"last_name",
		"role",
		"is_staff",
		"is_active",
	)
	list_filter = ("role", "is_staff", "is_superuser", "is_active", "groups")
	search_fields = ("username", "first_name", "last_name", "email")
	fieldsets = DjangoUserAdmin.fieldsets + (("User Role", {"fields": ("role",)}),)
	add_fieldsets = DjangoUserAdmin.add_fieldsets + (
		("User Role", {"classes": ("wide",), "fields": ("role",)}),
	)

