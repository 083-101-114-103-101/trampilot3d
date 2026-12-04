#pragma once

#include "CoreMinimal.h"

/** The car models of the street (Tools/build-street-life.py) and how a car is chosen and painted: shared by the route's
 *  traffic (ATrampilotTraffic) and the parked cars of the city cells (UTrampilotCityCells). */
namespace TrampilotCars
{
	constexpr int32 NumCarModels = 16;
	// Per-instance data, the same layout as the facade parts: 0-2 primary colour, 3 random, 4-6 secondary colour, 7 lights on.
	constexpr int32 NumFloats = 8;

	inline const TCHAR* const CarModels[NumCarModels] = { TEXT("SM_Car_Hatch"), TEXT("SM_Car_Estate"), TEXT("SM_Car_Van"), TEXT("SM_Car_Sedan"),
		TEXT("SM_Car_City"), TEXT("SM_Car_Suv"), TEXT("SM_Car_Coupe"), TEXT("SM_Car_Mpv"), TEXT("SM_Car_Taxi"), TEXT("SM_Car_Box"),
		TEXT("SM_Car_Micro"), TEXT("SM_Car_Fastback"), TEXT("SM_Car_Sprinter"), TEXT("SM_Car_LargeSuv"), TEXT("SM_Car_Bus"), TEXT("SM_Car_Refuse") };

	inline uint32 NextRandom(uint32& Seed)
	{
		Seed = Seed * 1664525u + 1013904223u;
		return Seed >> 8;
	}

	inline double UnitRandom(uint32& Seed)
	{
		return double(NextRandom(Seed) & 0xFFFFu) / 65535.0;
	}

	/** Which model a car is: hatchbacks, estates and SUVs most often, delivery trucks and taxis now and then. */
	inline int32 CarModelFor(double Roll)
	{
		static const double Shares[NumCarModels] = { 0.17, 0.15, 0.05, 0.08, 0.09, 0.15, 0.03, 0.06, 0.04, 0.03, 0.03, 0.06, 0.03, 0.02, 0.01, 0.005 };
		double Sum = 0.0;
		for (int32 Model = 0; Model < NumCarModels; ++Model)
		{
			Sum += Shares[Model];
			if (Roll < Sum)
			{
				return Model;
			}
		}
		return 0;
	}

	/** A parked car: a truck or bus is too long for a marked space, a van stands there instead. */
	inline int32 ParkedModelFor(double Roll)
	{
		const int32 Chosen = CarModelFor(Roll);
		return (Chosen == 9 || Chosen >= 14) ? 2 : Chosen;
	}

	/** What stands in Swiss streets: mostly white, black, grey and silver. Delivery trucks and high-roof vans are
	 *  nearly all white, the buses and the city's refuse trucks white. */
	inline FLinearColor PaintFor(int32 Model, uint32& Seed)
	{
		struct FWeighted { FLinearColor Colour; int32 Weight; };
		static const FWeighted Paints[] = {
			{ FLinearColor(0.72f, 0.72f, 0.71f), 22 }, { FLinearColor(0.012f, 0.012f, 0.014f), 18 }, { FLinearColor(0.07f, 0.075f, 0.08f), 16 },
			{ FLinearColor(0.40f, 0.41f, 0.42f), 16 }, { FLinearColor(0.03f, 0.07f, 0.22f), 10 }, { FLinearColor(0.33f, 0.02f, 0.02f), 6 },
			{ FLinearColor(0.03f, 0.08f, 0.05f), 3 }, { FLinearColor(0.46f, 0.40f, 0.30f), 3 }, { FLinearColor(0.22f, 0.34f, 0.46f), 4 },
			{ FLinearColor(0.62f, 0.42f, 0.02f), 2 } };
		int32 Total = 0;
		for (const FWeighted& Entry : Paints)
		{
			Total += Entry.Weight;
		}
		int32 Roll = int32(NextRandom(Seed) % uint32(Total));
		FLinearColor Paint = Paints[0].Colour;
		for (const FWeighted& Entry : Paints)
		{
			Roll -= Entry.Weight;
			if (Roll < 0)
			{
				Paint = Entry.Colour;
				break;
			}
		}
		if (Model == 14)
		{
			return FLinearColor(0.72f, 0.73f, 0.74f);
		}
		if (Model == 15)
		{
			return FLinearColor(0.70f, 0.71f, 0.70f);
		}
		return (Model == 9 || Model == 12) && UnitRandom(Seed) < 0.8 ? FLinearColor(0.74f, 0.74f, 0.73f) : Paint;
	}
}
