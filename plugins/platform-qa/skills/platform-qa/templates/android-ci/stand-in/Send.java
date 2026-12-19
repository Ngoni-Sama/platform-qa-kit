package com.example.standin;

import android.app.Activity;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Person;
import android.os.Bundle;

/**
 * Posts a chat notification: --es chat NAME --es base MILLIS --es messages "id:text;id:text".
 * In the text, _ is a space and {uXXXX} is a character by code, e.g. {uD83D}{uDCF7} for a camera.
 */
public class Send extends Activity {
  @Override protected void onCreate(Bundle state) {
    super.onCreate(state);
    String chat = getIntent().getStringExtra("chat");
    long base = Long.parseLong(getIntent().getStringExtra("base"));
    NotificationManager manager = getSystemService(NotificationManager.class);
    manager.createNotificationChannel(new NotificationChannel("m", "Messages", NotificationManager.IMPORTANCE_DEFAULT));
    Person sender = new Person.Builder().setName(chat).build();
    Notification.MessagingStyle style = new Notification.MessagingStyle(new Person.Builder().setName("You").build());
    for (String part : getIntent().getStringExtra("messages").split(";")) {
      String[] pair = part.split(":", 2);
      style.addMessage(decode(pair[1]), base + Long.parseLong(pair[0]) * 1000, sender);
    }
    manager.notify(chat, 1, new Notification.Builder(this, "m")
        .setSmallIcon(android.R.drawable.stat_notify_chat).setStyle(style).build());
    finish();
  }

  private static String decode(String text) {
    StringBuilder out = new StringBuilder();
    for (int i = 0; i < text.length(); i++) {
      if (text.startsWith("{u", i) && i + 6 < text.length() && text.charAt(i + 6) == '}') {
        out.append((char) Integer.parseInt(text.substring(i + 2, i + 6), 16));
        i += 6;
      } else {
        out.append(text.charAt(i) == '_' ? ' ' : text.charAt(i));
      }
    }
    return out.toString();
  }
}
