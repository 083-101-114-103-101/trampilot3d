#pragma once

#include "CoreMinimal.h"
#include "GameFramework/Actor.h"
#include "Interfaces/IHttpRequest.h"
#include "TrampilotWeather.generated.h"

class ADirectionalLight;
class AExponentialHeightFog;
class AVolumetricCloud;
class UMaterialInstanceDynamic;
class UMaterialParameterCollection;
class UProceduralMeshComponent;

/** Weather as the game uses it. */
struct FTramWeatherState
{
	float TemperatureC = 18.0f;
	float CloudCover = 0.35f;        // 0 clear .. 1 overcast
	float RainMmPerHour = 0.0f;
	float SnowCmPerHour = 0.0f;
	float WindKmh = 8.0f;
	float GustKmh = 15.0f;
	float WindDirectionDeg = 240.0f; // where the wind comes from
	float VisibilityM = 25000.0f;
	float HumidityPct = 60.0f;
};

/**
 * Sets the sky, light, fog, rain and wet streets from the current weather in Zurich.
 *
 * Live data (refreshed every ten minutes):
 *   - MeteoSwiss SwissMetNet, station Zürich/Fluntern: measured temperature, rain, wind and humidity
 *     (open government data, source: MeteoSwiss)
 *   - Open-Meteo: cloud cover, visibility and weather type from the MeteoSwiss ICON forecast models
 * The requests contain only the fixed coordinates of the route, nothing about the player.
 *
 * Command line: -Weather=live (default) | clear | cloudy | overcast | rain | storm | fog,
 * -Time=21:30 for the sun at that local time instead of now, -FixedSun for the level's fixed afternoon sun,
 * -Season=spring | summer | autumn | winter for another time of year than today's.
 *
 * Season: the date sets how high the sun climbs and how long the day is, and through MPC_Weather (Autumn,
 * LeafAmount) the colour and the amount of leaves on the trees.
 *
 * Time of day: once the sun is low, the windows of the facades and the street lamps come on (the lamps
 * through ATrampilotRoute::SetNight), and the sun light hands over to a faint moon light.
 */
UCLASS()
class TRAMPILOT_API ATrampilotWeather : public AActor
{
	GENERATED_BODY()

public:
	ATrampilotWeather();

	virtual void BeginPlay() override;
	virtual void Tick(float DeltaSeconds) override;

	/** Fetch the real weather. If false, or without a network, the preset below is used. */
	UPROPERTY(EditAnywhere, Category = "Weather")
	bool bUseLiveWeather = true;

	/** clear, cloudy, overcast, rain, storm or fog. */
	UPROPERTY(EditAnywhere, Category = "Weather")
	FString Preset = TEXT("cloudy");

	UPROPERTY(EditAnywhere, Category = "Weather")
	float RefreshMinutes = 10.0f;

	/** Position of the sun from the real date and time in Zurich (night included). */
	UPROPERTY(EditAnywhere, Category = "Weather")
	bool bUseRealTime = true;

	/** One line for the driver display, e.g. "Zurich now: 3 C, overcast, wind 6 km/h". */
	FString GetSummary() const;
	const FTramWeatherState& GetWeather() const { return Current; }
	bool IsLive() const { return bHaveForecast || bHaveMeasurement; }

	/** Steps through "as started", dusk and night (the T key). Returns the name of the new setting. */
	FString CycleTimeOfDay();

	/** 0 by day, 1 at night, in between at dusk and dawn. */
	float GetNight() const { return Night; }
	/** 0 dry .. 1 soaked: how wet the street and the rails are. */
	float GetWetness() const { return FMath::Clamp(Current.RainMmPerHour / 1.5f, 0.0f, 1.0f); }
	/** 0..1: snow lying on the ground (builds up while it snows, melts above freezing). */
	float GetSnowCover() const { return SnowCover; }
	/** Day of the year shown (today, or the -Season one). */
	int32 GetDayOfYear() const { return ShownDayOfYear(); }
	/** 0..1: fallen leaves on the rails, from late September to early December (crushed wet leaves are the
	 *  slipperiest rails of the year). */
	float GetLeafFall() const
	{
		const float Day = float(ShownDayOfYear());
		return Day < 200.0f ? 0.0f : FMath::SmoothStep(265.0f, 300.0f, Day) * (1.0f - FMath::SmoothStep(330.0f, 345.0f, Day));
	}
	/** Degrees above the horizon. */
	double GetSunElevation() const { return SunElevation; }
	/** The clock in the cab: the fixed time of day when one was set, otherwise the real local time. */
	FString GetClockText() const
	{
		if (bFixedTime && !bUseRealTime)
		{
			return FString::Printf(TEXT("%02d:%02d"), int32(FixedLocalHours), int32(FMath::Frac(FixedLocalHours) * 60.0));
		}
		const FDateTime Now = FDateTime::Now();
		return FString::Printf(TEXT("%02d:%02d"), Now.GetHour(), Now.GetMinute());
	}

private:
	UPROPERTY(VisibleAnywhere, Category = "Weather")
	TObjectPtr<USceneComponent> SceneRoot;

	UPROPERTY(Transient)
	TObjectPtr<UProceduralMeshComponent> RainMesh;

	UPROPERTY(Transient)
	TObjectPtr<UMaterialInstanceDynamic> RainMaterial;

	UPROPERTY(Transient)
	TObjectPtr<UMaterialInstanceDynamic> CloudMaterial;

	UPROPERTY(Transient)
	TObjectPtr<UMaterialParameterCollection> WeatherCollection;

	TWeakObjectPtr<ADirectionalLight> Sun;
	TWeakObjectPtr<AVolumetricCloud> Clouds;
	TWeakObjectPtr<AExponentialHeightFog> Fog;
	TWeakObjectPtr<class ASkyLight> SkyLightActor;
	TWeakObjectPtr<class APostProcessVolume> PostProcess;
	float BaseSkyIntensity = 1.0f;

	FTramWeatherState Target;    // what the data says
	FTramWeatherState Current;   // what is shown, eased towards Target
	float DepartureClock = 0.0f; // seconds until the stop displays are updated again
	bool bHaveForecast = false;
	bool bHaveMeasurement = false;
	int32 WeatherCode = -1;
	FString MeasuredAt;
	float BaseSunIntensity = 8.0f;
	double Latitude = 47.3872;
	double Longitude = 8.5280;
	double NextRefresh = 0.0;
	bool bFirstApply = true;

	bool bFixedTime = false;         // -Time=HH:MM
	double FixedLocalHours = 12.0;
	int32 TimeStep = 0;              // 0 as started, 1 midday, 2 dusk, 3 night (the T key)
	int32 SeasonDay = -1;            // day of the year to show instead of today (-Season=...), -1 = today
	float SnowCover = 0.0f;          // snow lying on the ground, 0..1
	/** How far the shown date is from today. */
	FTimespan SeasonShift() const;
	int32 ShownDayOfYear() const;
	bool bStartedWithRealTime = false;
	bool bStartedWithFixedTime = false;
	double StartedLocalHours = 12.0;
	FRotator LevelSunRotation = FRotator::ZeroRotator;

	/** Sun position at a UTC time: degrees above the horizon and degrees clockwise from north. */
	void SolarPosition(const FDateTime& Utc, double& OutElevation, double& OutAzimuth) const;
	double SunElevation = 45.0;
	float Night = 0.0f;
	float SunStrength = 1.0f;        // 1 by day, 0 below the horizon, a trace when the light plays the moon
	bool bMoon = false;
	TWeakObjectPtr<class ATrampilotRoute> Route;

	void FindSceneActors();
	void BuildRain();
	void ApplyPreset(const FString& Name);
	void RequestLiveWeather();
	void OnForecast(FHttpRequestPtr Request, FHttpResponsePtr Response, bool bSucceeded);
	void OnMeasurement(FHttpRequestPtr Request, FHttpResponsePtr Response, bool bSucceeded);
	void Apply(float DeltaSeconds);
	void ApplySunPosition();
};
