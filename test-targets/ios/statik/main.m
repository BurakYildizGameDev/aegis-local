// Bilinen hatalı iOS statik analiz hedefi (Faz 19a). Çalıştırılmaz; yalnız derlenip incelenir.
#import <Contacts/Contacts.h>
#import <UIKit/UIKit.h>
#include <stdlib.h>
#include <string.h>

#ifdef HATALI
static NSString *const kSunucu = @"http://api.aegis-ornek.test/v1";
static NSString *const kAnahtar = @"AKIAQ7R2M9X4T8W6Z3LP";  // sahte
#endif

@interface Uygulama : UIResponder <UIApplicationDelegate>
@end

@implementation Uygulama
- (BOOL)application:(UIApplication *)app didFinishLaunchingWithOptions:(NSDictionary *)options {
    char hedef[64];
    [NSUserDefaults.standardUserDefaults setBool:YES forKey:@"acildi"];  // nedeni gizlilik bildiriminde yazılmalı
    const char *ad = app.description.UTF8String;
#ifdef HATALI
    strcpy(hedef, ad);  // SDK bunu __strcpy_chk'ye çevirir: denetimli sürüm STATIC-IOS-012 değildir
    NSLog(@"%s %d %@ %@ %@", hedef, rand(), kSunucu, kAnahtar, [CNContactStore new]);
    [NSData.data writeToFile:@"/tmp/x" options:NSDataWritingAtomic error:nil];
    [NSFileManager.defaultManager setAttributes:@{NSFileProtectionKey : NSFileProtectionNone}
                                   ofItemAtPath:@"/tmp/x"
                                          error:nil];
#else
    strlcpy(hedef, ad, sizeof hedef);
    NSLog(@"%s", hedef);
#endif
    return YES;
}
@end

int main(int argc, char *argv[]) {
    @autoreleasepool {
        return UIApplicationMain(argc, argv, nil, NSStringFromClass(Uygulama.class));
    }
}
