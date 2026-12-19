from django.contrib import admin

from .models import Bucket, RiderProfile, WeeklyRecord

admin.site.register([RiderProfile, Bucket, WeeklyRecord])
