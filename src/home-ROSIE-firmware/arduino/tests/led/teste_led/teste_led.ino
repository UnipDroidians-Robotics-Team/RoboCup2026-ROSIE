#include <Adafruit_NeoPixel.h>

#define PIN1 14
#define PIN2 17

#define NUMPIXELS 30


//A0 A3
Adafruit_NeoPixel pixels1(NUMPIXELS, PIN1, NEO_GRB + NEO_KHZ800);
Adafruit_NeoPixel pixels2(NUMPIXELS, PIN2, NEO_GRB + NEO_KHZ800);

long t_led_1 = 0;
long t_led_2 = 0;
int i1 = 0;
int i2 = 0;

int led = 1;
int flag_led = 1;

float set_vel_md = 10;
float set_vel_me = -10;

int time_led_1 = 50;
int time_led_2 = 50;

void setup() {
  pixels1.begin();
  pixels2.begin();
}

void loop() {


  if((millis() - t_led_1) > time_led_1){
    if(flag_led == 1){
      i1++;
      pixels1.clear();
      if(set_vel_md > 0){
        pixels1.setPixelColor(constrain(i1 - 7, 0, NUMPIXELS - 1), pixels1.Color(0, 0, 5));
        pixels1.setPixelColor(constrain(i1 - 6, 0, NUMPIXELS - 1), pixels1.Color(0, 0, 5));
        pixels1.setPixelColor(constrain(i1 - 5, 0, NUMPIXELS - 1), pixels1.Color(0, 0, 10));
        pixels1.setPixelColor(constrain(i1 - 4, 0, NUMPIXELS - 1), pixels1.Color(0, 0, 30));
        pixels1.setPixelColor(constrain(i1 - 3, 0, NUMPIXELS - 1), pixels1.Color(0, 0, 50)); 
        pixels1.setPixelColor(constrain(i1 - 2, 0, NUMPIXELS - 1), pixels1.Color(0, 0, 80)); 
        pixels1.setPixelColor(constrain(i1 - 1, 0, NUMPIXELS - 1), pixels1.Color(0, 0, 100)); 
        pixels1.setPixelColor(i1, pixels1.Color(0, 0, 200)); 
      }
      else if(set_vel_md < 0){
        pixels1.setPixelColor(constrain(NUMPIXELS - (i1 - 7), 0, NUMPIXELS - 1), pixels1.Color(0, 0, 5));
        pixels1.setPixelColor(constrain(NUMPIXELS - (i1 - 6), 0, NUMPIXELS - 1), pixels1.Color(0, 0, 5));
        pixels1.setPixelColor(constrain(NUMPIXELS - (i1 - 5), 0, NUMPIXELS - 1), pixels1.Color(0, 0, 10));
        pixels1.setPixelColor(constrain(NUMPIXELS - (i1 - 4), 0, NUMPIXELS - 1), pixels1.Color(0, 0, 30));
        pixels1.setPixelColor(constrain(NUMPIXELS - (i1 - 3), 0, NUMPIXELS - 1), pixels1.Color(0, 0, 50)); 
        pixels1.setPixelColor(constrain(NUMPIXELS - (i1 - 2), 0, NUMPIXELS - 1), pixels1.Color(0, 0, 80)); 
        pixels1.setPixelColor(constrain(NUMPIXELS - (i1 - 1), 0, NUMPIXELS - 1), pixels1.Color(0, 0, 100)); 
        pixels1.setPixelColor(NUMPIXELS - i1, pixels1.Color(0, 0, 200)); 
      }
      pixels1.show(); 
    }

    if(i1 > NUMPIXELS+7){
      i1 = 0;
      if(led == 0){
        flag_led = 0;
        pixels1.clear();
        pixels1.show(); 
        pixels2.clear();
        pixels2.show();
      }
    }
    t_led_1 = millis();
  }




  if((millis() - t_led_2) > time_led_2){
    if(flag_led == 1){
      i2++;
      pixels2.clear();

      if(set_vel_me > 0){
        pixels2.setPixelColor(constrain(NUMPIXELS - (i2 - 7), 0, NUMPIXELS - 1), pixels2.Color(0, 0, 5));
        pixels2.setPixelColor(constrain(NUMPIXELS - (i2 - 6), 0, NUMPIXELS - 1), pixels2.Color(0, 0, 5));
        pixels2.setPixelColor(constrain(NUMPIXELS - (i2 - 5), 0, NUMPIXELS - 1), pixels2.Color(0, 0, 10));
        pixels2.setPixelColor(constrain(NUMPIXELS - (i2 - 4), 0, NUMPIXELS - 1), pixels2.Color(0, 0, 30));
        pixels2.setPixelColor(constrain(NUMPIXELS - (i2 - 3), 0, NUMPIXELS - 1), pixels2.Color(0, 0, 50)); 
        pixels2.setPixelColor(constrain(NUMPIXELS - (i2 - 2), 0, NUMPIXELS - 1), pixels2.Color(0, 0, 80)); 
        pixels2.setPixelColor(constrain(NUMPIXELS - (i2 - 1), 0, NUMPIXELS - 1), pixels2.Color(0, 0, 100)); 
        pixels2.setPixelColor(NUMPIXELS - i2, pixels2.Color(0, 0, 200)); 
      }
      else if(set_vel_me < 0){
        pixels2.setPixelColor(constrain(i2 - 7, 0, NUMPIXELS - 1), pixels2.Color(0, 0, 5));
        pixels2.setPixelColor(constrain(i2 - 6, 0, NUMPIXELS - 1), pixels2.Color(0, 0, 5));
        pixels2.setPixelColor(constrain(i2 - 5, 0, NUMPIXELS - 1), pixels2.Color(0, 0, 10));
        pixels2.setPixelColor(constrain(i2 - 4, 0, NUMPIXELS - 1), pixels2.Color(0, 0, 30));
        pixels2.setPixelColor(constrain(i2 - 3, 0, NUMPIXELS - 1), pixels2.Color(0, 0, 50)); 
        pixels2.setPixelColor(constrain(i2 - 2, 0, NUMPIXELS - 1), pixels2.Color(0, 0, 80)); 
        pixels2.setPixelColor(constrain(i2 - 1, 0, NUMPIXELS - 1), pixels2.Color(0, 0, 100)); 
        pixels2.setPixelColor(i2, pixels2.Color(0, 0, 200));
      }
      pixels2.show();
    }

    if(i2 > NUMPIXELS+4){
      i2 = -3;
      if(led == 0){
        flag_led = 0;
        pixels1.clear();
        pixels1.show(); 
        pixels2.clear();
        pixels2.show();
      }
    }
    t_led_2 = millis();
  }





  /*
  for (int i = -4; i < NUMPIXELS1+4; i++) {
    pixels1.clear();
    pixels2.clear();
    pixels1.setPixelColor(constrain(i - 4, 0, NUMPIXELS1 - 1), pixels1.Color(0, 0, 5));
    pixels1.setPixelColor(constrain(i - 3, 0, NUMPIXELS1 - 1), pixels1.Color(0, 0, 20)); 
    pixels1.setPixelColor(constrain(i - 2, 0, NUMPIXELS1 - 1), pixels1.Color(0, 0, 50)); 
    pixels1.setPixelColor(constrain(i - 1, 0, NUMPIXELS1 - 1), pixels1.Color(0, 0, 100)); 
    pixels1.setPixelColor(constrain(i + 1, 0, NUMPIXELS1 - 1), pixels1.Color(0, 0, 100)); 
    pixels1.setPixelColor(constrain(i + 2, 0, NUMPIXELS1 - 1), pixels1.Color(0, 0, 50)); 
    pixels1.setPixelColor(constrain(i + 3, 0, NUMPIXELS1 - 1), pixels1.Color(0, 0, 20)); 
    pixels1.setPixelColor(constrain(i + 4, 0, NUMPIXELS1 - 1), pixels1.Color(0, 0, 5)); 
    pixels1.setPixelColor(i, pixels1.Color(0, 0, 200)); 

    pixels2.setPixelColor(constrain(i - 4, 0, NUMPIXELS1 - 1), pixels2.Color(0, 0, 5));
    pixels2.setPixelColor(constrain(i - 3, 0, NUMPIXELS1 - 1), pixels2.Color(0, 0, 20)); 
    pixels2.setPixelColor(constrain(i - 2, 0, NUMPIXELS1 - 1), pixels2.Color(0, 0, 50)); 
    pixels2.setPixelColor(constrain(i - 1, 0, NUMPIXELS1 - 1), pixels2.Color(0, 0, 100)); 
    pixels2.setPixelColor(constrain(i + 1, 0, NUMPIXELS1 - 1), pixels2.Color(0, 0, 100)); 
    pixels2.setPixelColor(constrain(i + 2, 0, NUMPIXELS1 - 1), pixels2.Color(0, 0, 50)); 
    pixels2.setPixelColor(constrain(i + 3, 0, NUMPIXELS1 - 1), pixels2.Color(0, 0, 20)); 
    pixels2.setPixelColor(constrain(i + 4, 0, NUMPIXELS1 - 1), pixels2.Color(0, 0, 5)); 
    pixels2.setPixelColor(i, pixels2.Color(0, 0, 200)); 
    // R,G,B 
    pixels1.show(); 
    pixels2.show();
    delay(100); 
  } */
}
